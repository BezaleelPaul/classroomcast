# Scaler/encoder quality test

Source: 1080p slide with small text, 10 s, 30 fps.
Output: Low profile 960x540 at 1.2 Mbps, x264 veryfast, no B-frames.
Reference: same slide downscaled to 540p with Lanczos, lossless FFV1.
SSIM/PSNR compare each encode against that reference.

| Scaler | SSIM (All) | PSNR (avg dB) | Encode wall | CPU |
|---|---:|---:|---:|---:|
| bilinear | 0.997129 | 38.500658 | 2.30 s | 252% |
| bicubic | 0.999410 | 48.851019 | 2.35 s | 264% |
| lanczos | 0.999679 | 55.416796 | 2.22 s | 292% |

The text zoom is in `text-zoom.png`. Bilinear is visibly softer; Lanczos and
bicubic are close, with Lanczos slightly ahead. SSIM is measured on the whole
frame, so the difference on small text is larger than the average suggests.
