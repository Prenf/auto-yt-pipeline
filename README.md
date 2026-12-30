# Bytefolk — Automated YouTube Pipeline (`auto-yt-pipeline`)

Fully automated, cloud-hosted YouTube pipeline for **Bytefolk** (channel language: `en`), running on GitHub Actions with deterministic visuals, fixed watermark lock, optional hybrid cast/crowd engine, Fact-Locked humanizer, controlled topic expansion, fixed description template, and guardrailed analytics self-tuning.

## Execution Architecture
- **Daily Short (9:16):** `.github/workflows/shorts_daily.yml` (`40 19 * * *` UTC)
- **Weekly Long-Form (16:9):** `.github/workflows/longform_periodic.yml` (`20 17 * * 3` UTC)
- **Selftest Suite:** `.github/workflows/bytefolk_selftest.yml` (manual)
- **Analytics Loop (4B):** `.github/workflows/bytefolk_analytics_loop.yml` (manual, dry-run by default)

## GitHub Secrets & Variables
### Secrets (`Settings → Secrets and variables → Actions → Secrets`)
- `YT_CLIENT_ID`
- `YT_CLIENT_SECRET`
- `YT_REFRESH_TOKEN`
- `YT_PRIVACY_STATUS` (`unlisted` recommended initially, then `public`)
- `SOURCE_FEEDS_JSON` (optional JSON array of `{"name": "...", "url": "..."}` feeds)

### Variables (`Settings → Secrets and variables → Actions → Variables`)
- `BYTEFOLK_EXT_ENABLED` (`true` to enable Patch 1: watermark, hybrid cast/crowd, humanizer, topic expansion)
- `BYTEFOLK_EXT_V2_ENABLED` (`true` to enable Patch 2: fixed description footer, weighted analytics ranking)
- `BYTEFOLK_ALLOW_SPOKEN_BRAND` (`false` by default)
- `BYTEFOLK_ENABLE_SPOKEN_SUBSCRIBE` (`false` by default)
