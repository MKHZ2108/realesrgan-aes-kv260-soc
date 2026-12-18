/*
 * cpu_int8_bench.c - Bit-exact C99 CPU inference benchmark for Real-ESRGAN x2plus INT8 (ABI v4)
 *
 * Pure C99 standard library (optional OpenMP via #ifdef _OPENMP).
 * Implements exact Real-ESRGAN x2plus ABI v4 graph and fixed-point rounding from pack_x2plus_hw.py.
 *
 * Build:
 *   gcc -O3 -std=c99 -fopenmp cpu_int8_bench.c -o cpu_int8_bench
 *   (or without OpenMP: gcc -O3 -std=c99 cpu_int8_bench.c -o cpu_int8_bench)
 *
 * Usage:
 *   cpu_int8_bench <model_v4.bin> <input_rgb_u8.raw> <width> <height> <output_rgb_u8.raw>
 *                  [--rrdb N] [--threads T] [--golden <golden_rgb_u8.raw>]
 */

#if !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 199309L
#endif

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#ifdef _OPENMP
#include <omp.h>
#endif

#define ABI_MAGIC   0x31583252u
#define ABI_VERSION 4u
#define MAX_RRDB    23
#define MAX_DIM     256

typedef struct {
    int cin;
    int cout;
    uint8_t conv_shift;
    uint8_t leaky_shift;
    uint8_t concat_shift;
    int32_t leaky_pos;
    int32_t leaky_neg;
    int32_t concat_mul[5];
    int32_t *bias;    /* [cout] */
    int32_t *coeff;   /* [cout] */
    int8_t  *weight;  /* [cout][9][cin] */
    int8_t  leaky_lut[256];
    int8_t  concat_lut[5][256];
} ConvLayer;

typedef struct {
    int32_t mul_a;
    int32_t mul_b;
    uint8_t shift;
} AddLayer;

typedef struct {
    ConvLayer conv[5];
    AddLayer  add_rdb;
} RdbBlock;

typedef struct {
    RdbBlock rdb[3];
    AddLayer add_rrdb;
} RrdbBlock;

typedef struct {
    uint32_t num_rrdb;
    int8_t   in_lut[256];
    uint8_t  out_lut[256];
    ConvLayer conv_first;
    RrdbBlock rrdb[MAX_RRDB];
    ConvLayer conv_body;
    AddLayer  add_trunk;
    ConvLayer conv_up1;
    ConvLayer conv_up2;
    ConvLayer conv_hr;
    ConvLayer conv_last;
} ModelV4;

static double now_sec(void) {
#ifdef _OPENMP
    return omp_get_wtime();
#elif defined(_WIN32)
    struct timespec ts;
    timespec_get(&ts, TIME_UTC);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
#endif
}

static uint32_t rd_u32(const uint8_t *p) {
    return (uint32_t)p[0]
         | ((uint32_t)p[1] << 8)
         | ((uint32_t)p[2] << 16)
         | ((uint32_t)p[3] << 24);
}

static int32_t rd_i32(const uint8_t *p) {
    return (int32_t)rd_u32(p);
}

static uint64_t rd_u64(const uint8_t *p) {
    return (uint64_t)rd_u32(p) | ((uint64_t)rd_u32(p + 4) << 32);
}

static inline int8_t requant_i8(int64_t val, uint8_t shift) {
    int64_t q;
    if (shift == 0) {
        q = val;
    } else {
        int64_t s = val + ((int64_t)1 << (shift - 1));
        if (s >= 0) {
            q = s >> shift;
        } else {
            uint64_t u = (uint64_t)(-(s + 1)) + 1ULL;
            uint64_t mask = ((uint64_t)1 << shift) - 1ULL;
            q = -(int64_t)((u + mask) >> shift);
        }
    }
    if (q < -127) return -127;
    if (q > 127) return 127;
    return (int8_t)q;
}

static uint8_t *read_entire_file(const char *path, size_t *out_size) {
    FILE *fp = fopen(path, "rb");
    if (!fp) return NULL;
    if (fseek(fp, 0, SEEK_END) != 0) {
        fclose(fp);
        return NULL;
    }
    long sz = ftell(fp);
    if (sz < 0) {
        fclose(fp);
        return NULL;
    }
    rewind(fp);
    uint8_t *buf = (uint8_t *)malloc((size_t)sz > 0 ? (size_t)sz : 1);
    if (!buf) {
        fclose(fp);
        return NULL;
    }
    size_t got = fread(buf, 1, (size_t)sz, fp);
    fclose(fp);
    if (got != (size_t)sz) {
        free(buf);
        return NULL;
    }
    *out_size = (size_t)sz;
    return buf;
}

static int parse_conv(const uint8_t *blob, size_t total_len, size_t *ptr,
                      int cin, int cout, ConvLayer *L) {
    size_t p = *ptr;
    if (p + 32 > total_len) return -1;

    memset(L, 0, sizeof(*L));
    L->cin = cin;
    L->cout = cout;
    L->conv_shift = blob[p + 0];
    L->leaky_shift = blob[p + 1];
    L->concat_shift = blob[p + 2];
    L->leaky_pos = rd_i32(blob + p + 4);
    L->leaky_neg = rd_i32(blob + p + 8);
    for (int i = 0; i < 5; i++) {
        L->concat_mul[i] = rd_i32(blob + p + 12 + i * 4);
    }
    p += 32;

    if (L->conv_shift > 31 || L->leaky_shift > 31 || L->concat_shift > 31) return -1;
    if (cin > 64 && L->concat_shift == 0) return -1;
    if (cin <= 64 && L->concat_shift != 0) return -1;

    int cin_g = (cin + 15) / 16;
    int cout_g = (cout + 15) / 16;
    int cout_pad = cout_g * 16;

    size_t pair_bytes = (size_t)cout_pad * 8;
    size_t w_bytes = (size_t)cout_g * (size_t)cin_g * 9 * 16 * 16;
    if (p + pair_bytes + w_bytes > total_len) return -1;

    L->bias = (int32_t *)malloc((size_t)cout * sizeof(int32_t));
    L->coeff = (int32_t *)malloc((size_t)cout * sizeof(int32_t));
    L->weight = (int8_t *)malloc((size_t)cout * 9 * (size_t)cin);
    if (!L->bias || !L->coeff || !L->weight) return -1;

    for (int oc = 0; oc < cout; oc++) {
        L->bias[oc] = rd_i32(blob + p + (size_t)oc * 8);
        L->coeff[oc] = rd_i32(blob + p + (size_t)oc * 8 + 4);
    }
    p += pair_bytes;

    /* Unpack weights from (og, ig, tap 0..8, lane 0..15, ic_in_g 0..15) to [oc][tap][ic] */
    const int8_t *w_raw = (const int8_t *)(blob + p);
    for (int oc = 0; oc < cout; oc++) {
        int og = oc >> 4;
        int lane = oc & 15;
        for (int tap = 0; tap < 9; tap++) {
            int8_t *dst = L->weight + ((size_t)oc * 9 + (size_t)tap) * (size_t)cin;
            for (int ic = 0; ic < cin; ic++) {
                int ig = ic >> 4;
                int ic_l = ic & 15;
                size_t src_idx = ((((size_t)og * (size_t)cin_g + (size_t)ig) * 9 + (size_t)tap) * 16
                                  + (size_t)lane) * 16 + (size_t)ic_l;
                dst[ic] = w_raw[src_idx];
            }
        }
    }
    p += w_bytes;
    *ptr = p;

    if (L->leaky_shift > 0) {
        for (int v = -128; v < 128; v++) {
            int32_t m = (v >= 0) ? L->leaky_pos : L->leaky_neg;
            L->leaky_lut[(uint8_t)(int8_t)v] = requant_i8((int64_t)v * (int64_t)m, L->leaky_shift);
        }
    }
    if (L->concat_shift > 0) {
        for (int s = 0; s < 5; s++) {
            for (int v = -128; v < 128; v++) {
                L->concat_lut[s][(uint8_t)(int8_t)v] =
                    requant_i8((int64_t)v * (int64_t)L->concat_mul[s], L->concat_shift);
            }
        }
    }
    return 0;
}

static int parse_add(const uint8_t *blob, size_t total_len, size_t *ptr, AddLayer *A) {
    size_t p = *ptr;
    if (p + 16 > total_len) return -1;
    A->mul_a = rd_i32(blob + p + 0);
    A->mul_b = rd_i32(blob + p + 4);
    uint64_t sh = rd_u64(blob + p + 8);
    if (sh > 31) return -1;
    A->shift = (uint8_t)sh;
    *ptr = p + 16;
    return 0;
}

static void free_conv(ConvLayer *L) {
    free(L->bias);
    free(L->coeff);
    free(L->weight);
    L->bias = NULL;
    L->coeff = NULL;
    L->weight = NULL;
}

static void free_model(ModelV4 *M) {
    free_conv(&M->conv_first);
    for (uint32_t r = 0; r < M->num_rrdb; r++) {
        for (int b = 0; b < 3; b++) {
            for (int k = 0; k < 5; k++) {
                free_conv(&M->rrdb[r].rdb[b].conv[k]);
            }
        }
    }
    free_conv(&M->conv_body);
    free_conv(&M->conv_up1);
    free_conv(&M->conv_up2);
    free_conv(&M->conv_hr);
    free_conv(&M->conv_last);
}

static int load_model_v4(const char *path, ModelV4 *M) {
    memset(M, 0, sizeof(*M));
    size_t len = 0;
    uint8_t *blob = read_entire_file(path, &len);
    if (!blob) {
        fprintf(stderr, "Error: cannot read model file '%s'\n", path);
        return -1;
    }
    if (len < 0x220) {
        fprintf(stderr, "Error: truncated v4 model (%zu bytes)\n", len);
        free(blob);
        return -1;
    }
    uint32_t magic = rd_u32(blob + 0);
    uint32_t version = rd_u32(blob + 4);
    uint32_t total_bytes = rd_u32(blob + 8);
    uint32_t num_rrdb = rd_u32(blob + 12);
    if (magic != ABI_MAGIC || version != ABI_VERSION || total_bytes != len ||
        num_rrdb < 1 || num_rrdb > MAX_RRDB) {
        fprintf(stderr, "Error: invalid v4 header (magic=0x%08x ver=%u total=%u len=%zu rrdb=%u)\n",
                magic, version, total_bytes, len, num_rrdb);
        free(blob);
        return -1;
    }

    M->num_rrdb = num_rrdb;
    memcpy(M->in_lut, blob + 0x20, 256);
    memcpy(M->out_lut, blob + 0x120, 256);

    size_t ptr = 0x220;
    int err = parse_conv(blob, len, &ptr, 12, 64, &M->conv_first);
    for (uint32_t r = 0; r < num_rrdb && err == 0; r++) {
        for (int b = 0; b < 3 && err == 0; b++) {
            RdbBlock *B = &M->rrdb[r].rdb[b];
            err |= parse_conv(blob, len, &ptr, 64, 32, &B->conv[0]);
            err |= parse_conv(blob, len, &ptr, 96, 32, &B->conv[1]);
            err |= parse_conv(blob, len, &ptr, 128, 32, &B->conv[2]);
            err |= parse_conv(blob, len, &ptr, 160, 32, &B->conv[3]);
            err |= parse_conv(blob, len, &ptr, 192, 64, &B->conv[4]);
            err |= parse_add(blob, len, &ptr, &B->add_rdb);
        }
        err |= parse_add(blob, len, &ptr, &M->rrdb[r].add_rrdb);
    }
    err |= parse_conv(blob, len, &ptr, 64, 64, &M->conv_body);
    err |= parse_add(blob, len, &ptr, &M->add_trunk);
    err |= parse_conv(blob, len, &ptr, 64, 64, &M->conv_up1);
    err |= parse_conv(blob, len, &ptr, 64, 64, &M->conv_up2);
    err |= parse_conv(blob, len, &ptr, 64, 64, &M->conv_hr);
    err |= parse_conv(blob, len, &ptr, 64, 3, &M->conv_last);

    free(blob);
    if (err != 0 || ptr != len) {
        fprintf(stderr, "Error: failed parsing v4 stream (err=%d ptr=%zu len=%zu)\n", err, ptr, len);
        free_model(M);
        return -1;
    }
    return 0;
}

static void run_conv(const ConvLayer *L, int h, int w,
                     const int8_t *const *srcs, const int *src_ch, int n_srcs,
                     int8_t *dst, int8_t *cat_buf) {
    const int cin = L->cin;
    const int cout = L->cout;
    const int hw = h * w;
    const int8_t *x_in;

    if (L->concat_shift != 0) {
        int off = 0;
        for (int s = 0; s < n_srcs; s++) {
            const int ch = src_ch[s];
            const int8_t *src = srcs[s];
            const int8_t *lut = L->concat_lut[s];
            #ifdef _OPENMP
            #pragma omp parallel for schedule(static) if (hw >= 1024)
            #endif
            for (int px = 0; px < hw; px++) {
                const int8_t *sp = src + (size_t)px * (size_t)ch;
                int8_t *dp = cat_buf + (size_t)px * (size_t)cin + off;
                for (int c = 0; c < ch; c++) {
                    dp[c] = lut[(uint8_t)sp[c]];
                }
            }
            off += ch;
        }
        x_in = cat_buf;
    } else {
        x_in = srcs[0];
    }

    const int row_stride = w * cin;
    const int8_t *weights = L->weight;
    const int32_t *bias = L->bias;
    const int32_t *coeff = L->coeff;
    const uint8_t conv_shift = L->conv_shift;
    const uint8_t has_leaky = (L->leaky_shift > 0) ? 1 : 0;
    const int8_t *leaky_lut = L->leaky_lut;

    #ifdef _OPENMP
    #pragma omp parallel for schedule(static)
    #endif
    for (int oy = 0; oy < h; oy++) {
        for (int ox = 0; ox < w; ox++) {
            int8_t *out_px = dst + ((size_t)oy * (size_t)w + (size_t)ox) * (size_t)cout;
            if (oy > 0 && oy < h - 1 && ox > 0 && ox < w - 1) {
                const int8_t *center = x_in + ((size_t)oy * (size_t)w + (size_t)ox) * (size_t)cin;
                const int8_t *xp0 = center - row_stride - cin;
                const int8_t *xp1 = center - row_stride;
                const int8_t *xp2 = center - row_stride + cin;
                const int8_t *xp3 = center - cin;
                const int8_t *xp4 = center;
                const int8_t *xp5 = center + cin;
                const int8_t *xp6 = center + row_stride - cin;
                const int8_t *xp7 = center + row_stride;
                const int8_t *xp8 = center + row_stride + cin;

                for (int oc = 0; oc < cout; oc++) {
                    const int8_t *w0 = weights + ((size_t)oc * 9) * (size_t)cin;
                    const int8_t *w1 = w0 + cin;
                    const int8_t *w2 = w1 + cin;
                    const int8_t *w3 = w2 + cin;
                    const int8_t *w4 = w3 + cin;
                    const int8_t *w5 = w4 + cin;
                    const int8_t *w6 = w5 + cin;
                    const int8_t *w7 = w6 + cin;
                    const int8_t *w8 = w7 + cin;

                    int32_t sum = 0;
                    for (int ic = 0; ic < cin; ic++) {
                        sum += (int32_t)xp0[ic] * (int32_t)w0[ic]
                             + (int32_t)xp1[ic] * (int32_t)w1[ic]
                             + (int32_t)xp2[ic] * (int32_t)w2[ic]
                             + (int32_t)xp3[ic] * (int32_t)w3[ic]
                             + (int32_t)xp4[ic] * (int32_t)w4[ic]
                             + (int32_t)xp5[ic] * (int32_t)w5[ic]
                             + (int32_t)xp6[ic] * (int32_t)w6[ic]
                             + (int32_t)xp7[ic] * (int32_t)w7[ic]
                             + (int32_t)xp8[ic] * (int32_t)w8[ic];
                    }
                    int64_t acc = (int64_t)bias[oc] + (int64_t)sum;
                    int8_t q = requant_i8(acc * (int64_t)coeff[oc], conv_shift);
                    if (has_leaky) {
                        q = leaky_lut[(uint8_t)q];
                    }
                    out_px[oc] = q;
                }
            } else {
                const int8_t *xp[9];
                for (int ky = 0; ky < 3; ky++) {
                    int iy = oy + ky - 1;
                    for (int kx = 0; kx < 3; kx++) {
                        int ix = ox + kx - 1;
                        int tap = ky * 3 + kx;
                        if (iy >= 0 && iy < h && ix >= 0 && ix < w) {
                            xp[tap] = x_in + ((size_t)iy * (size_t)w + (size_t)ix) * (size_t)cin;
                        } else {
                            xp[tap] = NULL;
                        }
                    }
                }
                for (int oc = 0; oc < cout; oc++) {
                    const int8_t *w_oc = weights + ((size_t)oc * 9) * (size_t)cin;
                    int32_t sum = 0;
                    for (int tap = 0; tap < 9; tap++) {
                        const int8_t *xr = xp[tap];
                        if (!xr) continue;
                        const int8_t *wr = w_oc + (size_t)tap * (size_t)cin;
                        for (int ic = 0; ic < cin; ic++) {
                            sum += (int32_t)xr[ic] * (int32_t)wr[ic];
                        }
                    }
                    int64_t acc = (int64_t)bias[oc] + (int64_t)sum;
                    int8_t q = requant_i8(acc * (int64_t)coeff[oc], conv_shift);
                    if (has_leaky) {
                        q = leaky_lut[(uint8_t)q];
                    }
                    out_px[oc] = q;
                }
            }
        }
    }
}

static void run_add(const AddLayer *A, size_t count,
                    const int8_t *a, const int8_t *b, int8_t *dst) {
    const int64_t ma = (int64_t)A->mul_a;
    const int64_t mb = (int64_t)A->mul_b;
    const uint8_t sh = A->shift;
    #ifdef _OPENMP
    #pragma omp parallel for schedule(static) if (count >= 16384)
    #endif
    for (size_t i = 0; i < count; i++) {
        dst[i] = requant_i8((int64_t)a[i] * ma + (int64_t)b[i] * mb, sh);
    }
}

static void nearest_2x_hwc(const int8_t *src, int h, int w, int ch, int8_t *dst) {
    const int out_w = w * 2;
    const size_t px_bytes = (size_t)ch;
    const size_t row_bytes = (size_t)out_w * px_bytes;
    #ifdef _OPENMP
    #pragma omp parallel for schedule(static) if (h >= 16)
    #endif
    for (int y = 0; y < h; y++) {
        const int8_t *srow = src + (size_t)y * (size_t)w * px_bytes;
        int8_t *drow0 = dst + (size_t)(y * 2) * row_bytes;
        int8_t *drow1 = drow0 + row_bytes;
        for (int x = 0; x < w; x++) {
            const int8_t *sp = srow + (size_t)x * px_bytes;
            memcpy(drow0 + (size_t)(x * 2) * px_bytes, sp, px_bytes);
            memcpy(drow0 + (size_t)(x * 2 + 1) * px_bytes, sp, px_bytes);
        }
        memcpy(drow1, drow0, row_bytes);
    }
}

static void print_usage(const char *prog) {
    fprintf(stderr,
            "Usage: %s <model_v4.bin> <input_rgb_u8.raw> <width> <height> <output_rgb_u8.raw> "
            "[--rrdb N] [--threads T] [--golden <golden_rgb_u8.raw>]\n",
            prog);
}

int main(int argc, char **argv) {
    if (argc < 6) {
        print_usage(argv[0]);
        return 1;
    }

    const char *model_path = argv[1];
    const char *input_path = argv[2];
    int width = atoi(argv[3]);
    int height = atoi(argv[4]);
    const char *output_path = argv[5];
    int req_rrdb = 0;
    int req_threads = 1;
    const char *golden_path = NULL;

#ifdef _OPENMP
    req_threads = omp_get_max_threads();
    if (req_threads < 1) req_threads = 1;
#endif

    for (int i = 6; i < argc; i++) {
        if (strcmp(argv[i], "--rrdb") == 0 && i + 1 < argc) {
            req_rrdb = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--threads") == 0 && i + 1 < argc) {
            req_threads = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--golden") == 0 && i + 1 < argc) {
            golden_path = argv[++i];
        } else {
            fprintf(stderr, "Unknown or incomplete option: %s\n", argv[i]);
            print_usage(argv[0]);
            return 1;
        }
    }

    if (width < 2 || width > MAX_DIM || height < 2 || height > MAX_DIM) {
        fprintf(stderr, "Error: width and height must be in 2..%d (got %dx%d)\n",
                MAX_DIM, width, height);
        return 1;
    }
    if (req_threads < 1) req_threads = 1;

    int active_threads = 1;
#ifdef _OPENMP
    omp_set_num_threads(req_threads);
    active_threads = req_threads;
#endif

    double t_load0 = now_sec();
    ModelV4 *M = (ModelV4 *)malloc(sizeof(ModelV4));
    if (!M) return 1;
    if (load_model_v4(model_path, M) != 0) {
        free(M);
        return 1;
    }
    double load_s = now_sec() - t_load0;

    uint32_t rrdb_run = M->num_rrdb;
    if (req_rrdb > 0 && (uint32_t)req_rrdb < M->num_rrdb) {
        rrdb_run = (uint32_t)req_rrdb;
    }

    size_t in_bytes_exp = (size_t)width * (size_t)height * 3;
    size_t in_size = 0;
    uint8_t *in_rgb = read_entire_file(input_path, &in_size);
    if (!in_rgb || in_size != in_bytes_exp) {
        fprintf(stderr, "Error: input raw '%s' size %zu != expected %zu\n",
                input_path, in_size, in_bytes_exp);
        free(in_rgb);
        free_model(M);
        free(M);
        return 1;
    }

    int pad_w = width + (width & 1);
    int pad_h = height + (height & 1);
    int lr_w = pad_w / 2;
    int lr_h = pad_h / 2;
    size_t lr_px = (size_t)lr_w * (size_t)lr_h;
    int up1_w = lr_w * 2, up1_h = lr_h * 2;
    int hr_w = lr_w * 4, hr_h = lr_h * 4;
    size_t up1_px = (size_t)up1_w * (size_t)up1_h;
    size_t hr_px = (size_t)hr_w * (size_t)hr_h;

    /* Workspace buffers */
    int8_t *x_un        = (int8_t *)malloc(lr_px * 12);
    int8_t *feat_first  = (int8_t *)malloc(lr_px * 64);
    int8_t *feat_rrdb   = (int8_t *)malloc(lr_px * 64);
    int8_t *feat_rdb    = (int8_t *)malloc(lr_px * 64);
    int8_t *x1          = (int8_t *)malloc(lr_px * 32);
    int8_t *x2          = (int8_t *)malloc(lr_px * 32);
    int8_t *x3          = (int8_t *)malloc(lr_px * 32);
    int8_t *x4          = (int8_t *)malloc(lr_px * 32);
    int8_t *x5          = (int8_t *)malloc(lr_px * 64);
    int8_t *feat_body   = (int8_t *)malloc(lr_px * 64);
    int8_t *cat_buf     = (int8_t *)malloc(lr_px * 192);
    int8_t *up1_buf     = (int8_t *)malloc(up1_px * 64);
    int8_t *up1_out     = (int8_t *)malloc(up1_px * 64);
    int8_t *hr_buf_a    = (int8_t *)malloc(hr_px * 64);
    int8_t *hr_buf_b    = (int8_t *)malloc(hr_px * 64);
    int8_t *feat_last   = (int8_t *)malloc(hr_px * 3);
    int out_w = width * 2;
    int out_h = height * 2;
    size_t out_bytes = (size_t)out_w * (size_t)out_h * 3;
    uint8_t *out_rgb = (uint8_t *)malloc(out_bytes);

    if (!x_un || !feat_first || !feat_rrdb || !feat_rdb || !x1 || !x2 || !x3 || !x4 ||
        !x5 || !feat_body || !cat_buf || !up1_buf || !up1_out || !hr_buf_a || !hr_buf_b ||
        !feat_last || !out_rgb) {
        fprintf(stderr, "Error: out of memory\n");
        return 1;
    }

    /* ---- Timed inference ---- */
    double t_infer0 = now_sec();

    /* 1) Reflect-pad to even pad_h x pad_w, apply in_lut, and 2x2 pixel-unshuffle to HWC(12) */
    for (int ly = 0; ly < lr_h; ly++) {
        for (int lx = 0; lx < lr_w; lx++) {
            int8_t *dst = x_un + ((size_t)ly * (size_t)lr_w + (size_t)lx) * 12;
            for (int dy = 0; dy < 2; dy++) {
                int sy = ly * 2 + dy;
                if (sy >= height) sy = height - 2;
                for (int dx = 0; dx < 2; dx++) {
                    int sx = lx * 2 + dx;
                    if (sx >= width) sx = width - 2;
                    const uint8_t *px = in_rgb + ((size_t)sy * (size_t)width + (size_t)sx) * 3;
                    int slot = dy * 2 + dx;
                    dst[0 * 4 + slot] = M->in_lut[px[0]];
                    dst[1 * 4 + slot] = M->in_lut[px[1]];
                    dst[2 * 4 + slot] = M->in_lut[px[2]];
                }
            }
        }
    }

    {
        const int8_t *srcs[1] = { x_un };
        int sch[1] = { 12 };
        run_conv(&M->conv_first, lr_h, lr_w, srcs, sch, 1, feat_first, cat_buf);
    }
    double t_first_end = now_sec();

    memcpy(feat_rrdb, feat_first, lr_px * 64);
    for (uint32_t r = 0; r < rrdb_run; r++) {
        memcpy(feat_rdb, feat_rrdb, lr_px * 64);
        for (int b = 0; b < 3; b++) {
            const RdbBlock *B = &M->rrdb[r].rdb[b];
            const int8_t *s0[1] = { feat_rdb };
            int c0[1] = { 64 };
            run_conv(&B->conv[0], lr_h, lr_w, s0, c0, 1, x1, cat_buf);

            const int8_t *s1[2] = { feat_rdb, x1 };
            int c1[2] = { 64, 32 };
            run_conv(&B->conv[1], lr_h, lr_w, s1, c1, 2, x2, cat_buf);

            const int8_t *s2[3] = { feat_rdb, x1, x2 };
            int c2[3] = { 64, 32, 32 };
            run_conv(&B->conv[2], lr_h, lr_w, s2, c2, 3, x3, cat_buf);

            const int8_t *s3[4] = { feat_rdb, x1, x2, x3 };
            int c3[4] = { 64, 32, 32, 32 };
            run_conv(&B->conv[3], lr_h, lr_w, s3, c3, 4, x4, cat_buf);

            const int8_t *s4[5] = { feat_rdb, x1, x2, x3, x4 };
            int c4[5] = { 64, 32, 32, 32, 32 };
            run_conv(&B->conv[4], lr_h, lr_w, s4, c4, 5, x5, cat_buf);

            run_add(&B->add_rdb, lr_px * 64, x5, feat_rdb, feat_rdb);
        }
        run_add(&M->rrdb[r].add_rrdb, lr_px * 64, feat_rdb, feat_rrdb, feat_rrdb);
    }
    double t_rrdb_end = now_sec();

    {
        const int8_t *s_body[1] = { feat_rrdb };
        int c_body[1] = { 64 };
        run_conv(&M->conv_body, lr_h, lr_w, s_body, c_body, 1, feat_body, cat_buf);
        run_add(&M->add_trunk, lr_px * 64, feat_first, feat_body, feat_body);

        nearest_2x_hwc(feat_body, lr_h, lr_w, 64, up1_buf);
        const int8_t *s_u1[1] = { up1_buf };
        int c_u1[1] = { 64 };
        run_conv(&M->conv_up1, up1_h, up1_w, s_u1, c_u1, 1, up1_out, cat_buf);

        nearest_2x_hwc(up1_out, up1_h, up1_w, 64, hr_buf_a);
        const int8_t *s_u2[1] = { hr_buf_a };
        int c_u2[1] = { 64 };
        run_conv(&M->conv_up2, hr_h, hr_w, s_u2, c_u2, 1, hr_buf_b, cat_buf);

        const int8_t *s_hr[1] = { hr_buf_b };
        run_conv(&M->conv_hr, hr_h, hr_w, s_hr, c_u2, 1, hr_buf_a, cat_buf);

        const int8_t *s_last[1] = { hr_buf_a };
        run_conv(&M->conv_last, hr_h, hr_w, s_last, c_u2, 1, feat_last, cat_buf);
    }

    /* Crop to out_h x out_w and map via out_lut */
    for (int y = 0; y < out_h; y++) {
        const int8_t *srow = feat_last + (size_t)y * (size_t)hr_w * 3;
        uint8_t *drow = out_rgb + (size_t)y * (size_t)out_w * 3;
        for (int x = 0; x < out_w * 3; x++) {
            drow[x] = M->out_lut[(int)srow[x] + 128];
        }
    }
    double t_infer1 = now_sec();

    double first_s = t_first_end - t_infer0;
    double rrdb_s  = t_rrdb_end - t_first_end;
    double tail_s  = t_infer1 - t_rrdb_end;
    double infer_s = t_infer1 - t_infer0;

    FILE *fout = fopen(output_path, "wb");
    if (!fout) {
        fprintf(stderr, "Error: cannot write output '%s'\n", output_path);
        return 1;
    }
    if (fwrite(out_rgb, 1, out_bytes, fout) != out_bytes) {
        fprintf(stderr, "Error: short write to '%s'\n", output_path);
        fclose(fout);
        return 1;
    }
    fclose(fout);

    printf("LOAD_S=%.6f\n", load_s);
    printf("INFER_S=%.6f\n", infer_s);
    printf("FIRST_S=%.6f\n", first_s);
    printf("RRDB_S=%.6f\n", rrdb_s);
    printf("TAIL_S=%.6f\n", tail_s);
    printf("RRDB_RUN=%u\n", rrdb_run);
    printf("THREADS=%d\n", active_threads);

    int rc = 0;
    if (golden_path) {
        size_t gsize = 0;
        uint8_t *gold = read_entire_file(golden_path, &gsize);
        if (!gold) {
            fprintf(stderr, "Error: cannot read golden file '%s'\n", golden_path);
            rc = 2;
        } else if (gsize != out_bytes) {
            printf("GOLDEN_DIFF=%zu\n", out_bytes);
            printf("GOLDEN_BYTES=%zu\n", out_bytes);
            rc = 2;
        } else {
            size_t diffs = 0;
            for (size_t i = 0; i < out_bytes; i++) {
                if (out_rgb[i] != gold[i]) diffs++;
            }
            printf("GOLDEN_DIFF=%zu\n", diffs);
            printf("GOLDEN_BYTES=%zu\n", out_bytes);
            if (diffs != 0) rc = 2;
        }
        free(gold);
    }

    free(x_un); free(feat_first); free(feat_rrdb); free(feat_rdb);
    free(x1); free(x2); free(x3); free(x4); free(x5);
    free(feat_body); free(cat_buf); free(up1_buf); free(up1_out);
    free(hr_buf_a); free(hr_buf_b); free(feat_last);
    free(in_rgb); free(out_rgb);
    free_model(M);
    free(M);
    return rc;
}
