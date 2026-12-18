/**
 * @file    realesrgan_regs.h
 * @brief   Register map and helper definitions for axi_R_ESRGAN_ACCELERATOR (ABI v4)
 *
 * SoC      : realesrgan_aes_soc (AMD Kria KV260, xck26-sfvc784-2LV-c)
 * IP VLNV  : doan.local:soc:axi_R_ESRGAN_ACCELERATOR:1.0 (rev 4)
 * Clock    : pl_clk1 = 200 MHz
 * Base Addr: 0xA000_0000 (4 KB range on PS M_AXI_HPM0_FPD)
 * DMA Range: 0x0000_0000 .. 0x7FFF_FFFF (HPC0_DDR_LOW, 2 GiB, 8-byte aligned)
 * Interrupt: irq (Level-High) -> zynq_ultra_ps_e_0/pl_ps_irq0[0]
 */

#ifndef REALESRGAN_REGS_H
#define REALESRGAN_REGS_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------------- */
/* System Address Map & Hardware Constants                                   */
/* ------------------------------------------------------------------------- */
#define REALESRGAN_BASE_ADDR            0xA0000000UL
#define REALESRGAN_ADDR_RANGE           0x00001000UL  /* 4 KB */

#define REALESRGAN_MAGIC_ID             0x31583252UL  /* "R2X1" little-endian */
#define REALESRGAN_ABI_VERSION          4U
#define REALESRGAN_MODEL_V4_23RRDB_SIZE 16821328UL    /* Full 23-RRDB packed blob */
#define REALESRGAN_LOCAL_WS_BYTES       1310720UL     /* 40 x URAM288 on-chip workspace cache (1.25 MiB) */

#define REALESRGAN_DDR_LOW_LIMIT        0x80000000UL  /* Exclusive upper bound (2 GiB) */
#define REALESRGAN_DMA_ALIGN_BYTES      8UL
#define REALESRGAN_MIN_ROI_DIM          2U
#define REALESRGAN_MAX_ROI_DIM          256U
#define REALESRGAN_MAX_CONV_LAYERS      351U

/* ------------------------------------------------------------------------- */
/* AXI4-Lite Register Byte Offsets (0x00 .. 0x3C)                            */
/* Note: Writes to 0x18..0x3C or START while BUSY return AXI SLVERR (2'b10). */
/* ------------------------------------------------------------------------- */
#define REALESRGAN_REG_ID               0x00U  /* RO  : 0x31583252 ("R2X1") */
#define REALESRGAN_REG_CONTROL          0x04U  /* WO  : bit0 = START (reads 0) */
#define REALESRGAN_REG_STATUS           0x08U  /* RO  : bit0=BUSY, bit1=DONE, bit2=ERROR */
#define REALESRGAN_REG_IRQ_STATUS       0x0CU  /* RW1C: bit0=IRQ pending (write 1 to clear) */
#define REALESRGAN_REG_ERROR_CODE       0x10U  /* RO  : Error code (see enum below) */
#define REALESRGAN_REG_LAYER_INDEX      0x14U  /* RO  : Completed Conv layers (0..351) */
#define REALESRGAN_REG_MODEL_BASE       0x18U  /* RW  : Physical addr of ABI v4 blob (8B aligned) */
#define REALESRGAN_REG_MODEL_BYTES      0x1CU  /* RW  : Size of ABI v4 blob in bytes (8B aligned) */
#define REALESRGAN_REG_WORKSPACE_BASE   0x20U  /* RW  : Physical addr of workspace (8B aligned) */
#define REALESRGAN_REG_WORKSPACE_BYTES  0x24U  /* RW  : Size of workspace in bytes */
#define REALESRGAN_REG_INPUT_BASE       0x28U  /* RW  : Physical addr of input RGB888 (8B aligned) */
#define REALESRGAN_REG_OUTPUT_BASE      0x2CU  /* RW  : Physical addr of output RGB888 x2 (8B aligned) */
#define REALESRGAN_REG_WIDTH            0x30U  /* RW  : Input ROI width  (2..256) */
#define REALESRGAN_REG_HEIGHT           0x34U  /* RW  : Input ROI height (2..256) */
#define REALESRGAN_REG_INPUT_STRIDE     0x38U  /* RW  : Input row stride in bytes  (>= 3 * WIDTH) */
#define REALESRGAN_REG_OUTPUT_STRIDE    0x3CU  /* RW  : Output row stride in bytes (>= 6 * WIDTH) */

/* ------------------------------------------------------------------------- */
/* Bitfield Definitions                                                      */
/* ------------------------------------------------------------------------- */
#define REALESRGAN_CTRL_START_MASK      (1UL << 0)

#define REALESRGAN_STATUS_BUSY_MASK     (1UL << 0)
#define REALESRGAN_STATUS_DONE_MASK     (1UL << 1)
#define REALESRGAN_STATUS_ERROR_MASK    (1UL << 2)

#define REALESRGAN_IRQ_PENDING_MASK     (1UL << 0)

/* ------------------------------------------------------------------------- */
/* Error Codes (REALESRGAN_REG_ERROR_CODE)                                   */
/* ------------------------------------------------------------------------- */
typedef enum {
    REALESRGAN_ERR_NONE         = 0U, /* No error */
    REALESRGAN_ERR_CONFIG       = 1U, /* Invalid ROI/stride, alignment, DDR_LOW bound, or buffer overlap */
    REALESRGAN_ERR_MODEL_HDR    = 2U, /* Invalid ABI v4 model header (magic/version/num_rrdb) */
    REALESRGAN_ERR_MODEL_PARAM  = 3U, /* Model truncated/out-of-bounds, shift > 31, or bad concat_shift */
    REALESRGAN_ERR_AXI          = 4U  /* Non-OKAY AXI4 M_AXI BRESP or RRESP */
} realesrgan_error_t;

/* ------------------------------------------------------------------------- */
/* Helper Functions                                                          */
/* ------------------------------------------------------------------------- */

/**
 * @brief Compute minimum required DDR workspace size (in bytes) for an input ROI.
 */
static inline uint32_t realesrgan_min_workspace_bytes(uint32_t width, uint32_t height)
{
    uint32_t pad_w    = width  + (width  & 1U);
    uint32_t pad_h    = height + (height & 1U);
    uint32_t plane_lr = (pad_w >> 1) * (pad_h >> 1);
    return 2624U * plane_lr;
}

/**
 * @brief Check if a physical DMA buffer lies within aligned DDR_LOW (< 0x8000_0000).
 */
static inline int realesrgan_is_valid_dma_region(uint32_t base_addr, uint32_t size_bytes)
{
    if ((base_addr & (REALESRGAN_DMA_ALIGN_BYTES - 1U)) != 0U) {
        return 0;
    }
    if (size_bytes == 0U) {
        return 0;
    }
    if ((uint64_t)base_addr + (uint64_t)size_bytes > (uint64_t)REALESRGAN_DDR_LOW_LIMIT) {
        return 0;
    }
    return 1;
}

#ifdef __cplusplus
}
#endif

#endif /* REALESRGAN_REGS_H */
