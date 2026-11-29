# Economic Well-Being Index

Interactive dashboard for visualizing economic indicators using Federal Reserve Economic Data (FRED).

## 🚀 Quick Deploy to GitHub

1. **Upload all files to your repository**
2. **Enable GitHub Pages**: Settings → Pages → Source: main branch  
3. **Your site is live!** at `https://yourusername.github.io/Well-Being-Index/`

## 📁 Files Included

- **index.html** - Main application (complete, self-contained, works standalone)
- **preview.html** - Same as index.html (for testing before deploy)
- **css/styles.css** - All stylesheets (extracted for reference)
- **js/app.js** - All JavaScript (extracted for reference)
- **data/sample-data.json** - Sample data structure for FRED integration
- **README.md** - This file

## 📈 Economic Sentiment Index

`sentiment.html` combines consumer surveys, polls, forecasters and prediction markets into one index of public sentiment on the economy, from 1952 to today (100 = the average since 1978).

- **sentiment.html** - The page ([live](https://markgsheppard.github.io/Well-Being-Index/sentiment.html))
- **data/sentiment.json** - The index and every source series, rebuilt each day by `.github/workflows/sentiment.yml`
- **data/history/** - The historical series, where each one comes from, and the method ([guide](data/history/README.md))
- **data/polls.csv** - Polls added by hand
- **data/manual_series.csv** - Other series added by hand (for example the Conference Board index)

## ✨ Features

- ✅ Click categories to reveal subcategories
- ✅ Multi-select indicators across categories
- ✅ Color-coded performance squares (light blue = poor, dark blue = excellent)
- ✅ Dynamic "The Economy is [X]" status word
- ✅ Weighted formula display with colored score
- ✅ Fully responsive (desktop, tablet, mobile)
- ✅ Social media links in footer
- ✅ FRED API integration ready

## 🔑 FRED API Key

Your API key: `6352ad3b393d3ab83709630e61d2b14e`

Currently using sample data. Ready for FRED API integration.

## 📱 Test Locally

```bash
# Open terminal in project folder
python -m http.server 8000

# Or python3 on some systems
python3 -m http.server 8000

# Visit: http://localhost:8000
```

Or simply open `index.html` or `preview.html` directly in your browser.

## 🎨 Customization

All styles and functionality are embedded in `index.html` for easy deployment.

Separate `css/styles.css` and `js/app.js` files are provided for reference and customization.

## 📞 Contact

**Mark G. Sheppard**
- 📧 msheppard@gradcenter.cuny.edu
- 📱 +1.408.384.2986
- 🌐 [markgsheppard.com](http://www.markgsheppard.com)
- [Facebook](https://www.facebook.com/markgsheppard) | [X/Twitter](https://x.com/markgsheppard) | [Bluesky](https://bsky.app/profile/markgsheppard.com)

---

Copyright © 2025 Mark G. Sheppard
