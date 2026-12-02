# Website health check

Crawl a website and get a report: broken links and images, slow pages, and pages without a title or meta description. Runs in a [PillDrops](https://pilldrops.com) sandbox, so nothing is installed on your machine.

[![Run on PillDrops](https://img.shields.io/badge/Run%20on-PillDrops-111?style=for-the-badge)](https://pilldrops.com/run?repo=pilldrops-oss/site-checker)

![Website health check report](screenshot.png)

## Run it

1. Click **Run on PillDrops** and sign in. The deploy page opens with this repo and its settings filled in.
2. Click **Create sandbox**, then open the preview.
3. Enter your site's URL and how many pages to crawl (up to 100), then click **Check**.

It follows links on the same site, then checks every link, image, stylesheet and script it found (up to 300) on any site. Check only sites you own or are allowed to test.

## What it costs

The sandbox has 2 vCPU and 1 GB of memory, about **$0.12 per hour** while it runs, billed per second. A 15-page check of pilldrops.com took 12 seconds. New accounts start with a free trial. See [pricing](https://pilldrops.com/pricing).

## How it works

`pilldrops.json` picks the `web-scraper` template, installs BeautifulSoup, and starts `python3 app.py` on port 8000. `app.py` crawls in a background thread and the page polls for the report. A page slower than 1.5 seconds counts as slow.

## Run it on your own machine

```sh
pip install requests beautifulsoup4
python3 app.py   # http://localhost:8000
```

## License

MIT
