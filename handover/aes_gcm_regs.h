/**
 * @file    aes_gcm_regs.h
 * @brief   Register map and control definitions for aes_final_ip (AES-256-GCM)
 *
 * SoC      : realesrgan_aes_soc (AMD Kria KV260, xck26-sfvc784-2LV-c)
 * IP VLNV  : doan.local:soc:aes_final_ip:1.0 (rev 1)
 * Clock    : pl_clk0 = 100 MHz
 * Base Addr: 0xA001_0000 (64 KB mapped; internally decodes low 8 bits 0x00..0xFC)
 * Interrupt: None (polling via STATUS[0])
 *
 * IMPORTANT HARDWARE NOTES:
 * 1. Word Order (MSB-first / Big-Endian word order):
 *    Multi-word fields map the most-significant 32-bit word to the lowest offset
 *    (e.g., KEY_W0 @ 0x00 = Key[255:224], ..., KEY_W7 @ 0x1C = Key[31:0]).
 * 2. Fixed Block Geometry per Operation (NIST SP 800-38D):
 *    Key = 256-bit, Nonce = 96-bit, Data = 4 x 128-bit (64 bytes), AAD = 160-bit (20 bytes),
 *    Tag = 128-bit.
 * 3. Edge-Triggered START:
 *    CONTROL[0] uses a rising-edge detector (0 -> 1). Software MUST clear CONTROL[0]
 *    back to 0 before initiating the next operation.
 */

#ifndef AES_GCM_REGS_H
#define AES_GCM_REGS_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------------- */
/* System Address Map & Hardware Constants                                   */
/* ------------------------------------------------------------------------- */
#define AES_GCM_BASE_ADDR               0xA0010000UL
#define AES_GCM_ADDR_RANGE              0x00010000UL  /* 64 KB mapped (256 B decoded) */

#define AES_GCM_MAGIC_UPPER16           0xAE52U       /* Upper 16 bits of 0xFC when reg63==0 */
#define AES_GCM_KEY_WORDS               8U            /* 256 bits */
#define AES_GCM_NONCE_WORDS             3U            /* 96 bits  */
#define AES_GCM_BLOCK_WORDS             4U            /* 128 bits per block */
#define AES_GCM_NUM_BLOCKS              4U            /* 4 x 128-bit = 64 bytes/op */
#define AES_GCM_AAD_WORDS               5U            /* 160 bits */
#define AES_GCM_TAG_WORDS               4U            /* 128 bits */

/* ------------------------------------------------------------------------- */
/* AXI4-Lite Register Byte Offsets (0x00 .. 0xFC)                            */
/* ------------------------------------------------------------------------- */

/* Key 256-bit (RW): W0 = Key[255:224] .. W7 = Key[31:0] */
#define AES_GCM_REG_KEY_BASE            0x00U
#define AES_GCM_REG_KEY(i)              (AES_GCM_REG_KEY_BASE + ((i) * 4U))      /* i = 0..7 */

/* Nonce 96-bit (RW): W0 = Nonce[95:64] .. W2 = Nonce[31:0] */
#define AES_GCM_REG_NONCE_BASE          0x20U
#define AES_GCM_REG_NONCE(i)            (AES_GCM_REG_NONCE_BASE + ((i) * 4U))    /* i = 0..2 */

/* Input Data 4 x 128-bit (RW): Plaintext (encrypt) or Ciphertext (decrypt) */
#define AES_GCM_REG_PT1_BASE            0x2CU  /* 0x2C .. 0x38 */
#define AES_GCM_REG_PT2_BASE            0x3CU  /* 0x3C .. 0x48 */
#define AES_GCM_REG_PT3_BASE            0x4CU  /* 0x4C .. 0x58 */
#define AES_GCM_REG_PT4_BASE            0x5CU  /* 0x5C .. 0x68 */
#define AES_GCM_REG_PT_WORD(blk, w)     (AES_GCM_REG_PT1_BASE + ((blk) * 16U) + ((w) * 4U))

/* AAD 160-bit (RW): W0 = AAD[159:128] .. W4 = AAD[31:0] */
#define AES_GCM_REG_AAD_BASE            0x6CU
#define AES_GCM_REG_AAD(i)              (AES_GCM_REG_AAD_BASE + ((i) * 4U))      /* i = 0..4 */

/* Control Register (RW) */
#define AES_GCM_REG_CONTROL             0x80U

/* Output Data 4 x 128-bit (RO; writes ignored): Ciphertext (encrypt) or Plaintext (decrypt) */
#define AES_GCM_REG_CT1_BASE            0x84U  /* 0x84 .. 0x90 */
#define AES_GCM_REG_CT2_BASE            0x94U  /* 0x94 .. 0xA0 */
#define AES_GCM_REG_CT3_BASE            0xA4U  /* 0xA4 .. 0xB0 */
#define AES_GCM_REG_CT4_BASE            0xB4U  /* 0xB4 .. 0xC0 */
#define AES_GCM_REG_CT_WORD(blk, w)     (AES_GCM_REG_CT1_BASE + ((blk) * 16U) + ((w) * 4U))

/* Computed Tag 128-bit (RO; writes ignored): W0 = Tag[127:96] .. W3 = Tag[31:0] */
#define AES_GCM_REG_TAG_BASE            0xC4U
#define AES_GCM_REG_TAG(i)              (AES_GCM_REG_TAG_BASE + ((i) * 4U))      /* i = 0..3 */

/* Status Register (RO; writes ignored) */
#define AES_GCM_REG_STATUS              0xD4U

/* Received Tag 128-bit for Decrypt Verification (RW): W0 = Tag_rx[127:96] .. W3 = Tag_rx[31:0] */
#define AES_GCM_REG_TAG_RX_BASE         0xD8U
#define AES_GCM_REG_TAG_RX(i)           (AES_GCM_REG_TAG_RX_BASE + ((i) * 4U))   /* i = 0..3 */

/* Scratchpad Registers (RW): slv_reg58 .. slv_reg62 */
#define AES_GCM_REG_SCRATCH_BASE        0xE8U
#define AES_GCM_REG_SCRATCH(i)          (AES_GCM_REG_SCRATCH_BASE + ((i) * 4U))  /* i = 0..4 */

/* Magic ID & Last Execution Cycle Count (RO when untouched / reset value 0) */
#define AES_GCM_REG_ID_CYCLES           0xFCU

/* ------------------------------------------------------------------------- */
/* Bitfield Definitions                                                      */
/* ------------------------------------------------------------------------- */

/* AES_GCM_REG_CONTROL (0x80) */
#define AES_GCM_CTRL_START_MASK         (1UL << 0)  /* Rising-edge triggered (0 -> 1) */
#define AES_GCM_CTRL_MODE_DECRYPT_MASK  (1UL << 1)  /* 0 = Encrypt, 1 = Decrypt */
#define AES_GCM_CTRL_SOFT_RST_MASK      (1UL << 2)  /* 1 = Hold core reset & clear latched status */

#define AES_GCM_MODE_ENCRYPT            0UL
#define AES_GCM_MODE_DECRYPT            AES_GCM_CTRL_MODE_DECRYPT_MASK

/* AES_GCM_REG_STATUS (0xD4) */
#define AES_GCM_STATUS_DONE_MASK        (1UL << 0)  /* Latched high until next start or soft_rst */
#define AES_GCM_STATUS_TAG_MATCH_MASK   (1UL << 1)  /* Latched high if decrypt tag matches */
#define AES_GCM_STATUS_SOFT_RST_MASK    (1UL << 2)  /* Reflects CONTROL[2] */

/* AES_GCM_REG_ID_CYCLES (0xFC) */
#define AES_GCM_ID_GET_MAGIC(val)       ((uint16_t)(((val) >> 16) & 0xFFFFU))
#define AES_GCM_ID_GET_CYCLES(val)      ((uint16_t)((val) & 0xFFFFU))

#ifdef __cplusplus
}
#endif

#endif /* AES_GCM_REGS_H */
