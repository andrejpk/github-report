# GitHub PR Activity Report

A Streamlit dashboard that visualizes your GitHub pull request activity over a configurable date range.

![Python](https://img.shields.io/badge/python-3.10+-blue) ![Streamlit](https://img.shields.io/badge/streamlit-1.44+-red)

## Features

- **PR volume by day and repository** — stacked bar charts and a repo × day heatmap
- **Auto-categorization** — PRs are classified as Feature, Bug Fix, or Dependency based on title, labels, and author (e.g. Dependabot)
- **Lines of code stats** — toggle between PR count and lines added/removed/net
- **Status filter** — view Merged (default), Open, Closed, or All PRs; merged PRs use the merge date
- **Browser timezone** — dates are grouped using your local timezone
- **Persistent filters** — selections are stored in the URL query string and survive page refresh
- **Any GitHub user** — defaults to whoever is logged in via the GitHub CLI

## Prerequisites

- [GitHub CLI](https://cli.github.com/) (`gh`) installed and authenticated (`gh auth login`)
- Python 3.10+

## Quickstart

```bash
pip install streamlit plotly pandas
streamlit run app.py
```

Open http://localhost:8501, adjust the filters in the sidebar, and click **Fetch PRs**.

## How it works

1. Searches the GitHub API (`search/issues`) for PRs authored by the selected user in the date range
2. Batch-fetches `additions`/`deletions` per PR via the GraphQL API
3. Categorizes each PR by heuristics (title keywords, labels, bot authors)
4. Renders interactive Plotly charts and a detail table in Streamlit
