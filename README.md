# Local Business & Lead Data Samples

Small 25-row CSV samples and field-coverage summaries (`stats.json`) I collect while testing and maintaining web scrapers for local business directories and service marketplaces.

Each folder in `drops/` includes a clean 25-row CSV so you can inspect the exact columns and data quality before writing your own parser or running a larger extraction.

## Latest samples

| Date | Dataset | Records checked | Sample CSV | Summary JSON |
|---|---|---:|---|---|
| 2026-12-19 | San Jose plumbers (Google Local Services Ads) | 50 | [sample_25_rows.csv](drops/2026-12-19-google-lsa-plumbers-san-jose/sample_25_rows.csv) | [stats.json](drops/2026-12-19-google-lsa-plumbers-san-jose/stats.json) |
| 2026-12-19 | San Jose junk removal pros (Thumbtack) | 30 | [sample_25_rows.csv](drops/2026-12-19-thumbtack-junk-removal-contractors/sample_25_rows.csv) | [stats.json](drops/2026-12-19-thumbtack-junk-removal-contractors/stats.json) |

## What the summaries measure

- Contact field coverage (phone, website, public email)
- Quote response times in minutes (median and 30+ minute share)
- Verification flags (Google Verified, Top Pro, active paid placements)
- Basic site checks (live-chat widget presence, ad pixels, CMS/CRM tags)

## Running a pull locally

```bash
pip install -r requirements.txt
export APIFY_TOKEN="your_token"
python pipeline.py --topic-index 0
```

You can also run it offline against a local Apify dataset directory:

```bash
python pipeline.py --topic-index 0 --local-dataset /path/to/storage/datasets/default
```

## Notes

- Samples only include publicly listed business contact fields.
- If you find a broken column or want a sample from a different city or trade, open an issue.
- Hosted actors and companion CLI scripts live on [Apify](https://apify.com/devil_port369-owner) and [GitHub](https://github.com/mk1995).
