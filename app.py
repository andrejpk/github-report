import streamlit as st
import subprocess
import json
import pandas as pd
import plotly.express as px
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from collections import defaultdict
import re

st.set_page_config(page_title="GitHub PR Activity", layout="wide")
st.title("📊 GitHub PR Activity Report")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@st.cache_data(ttl=300)
def get_logged_in_user() -> str:
    result = subprocess.run(
        ["gh", "api", "user", "--jq", ".login"],
        capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


_STATUS_QUERY = {
    "Merged": ("is:merged", "merged"),
    "Open": ("is:open", "created"),
    "Closed (not merged)": ("is:closed is:unmerged", "closed"),
    "All": ("", "created"),
}


@st.cache_data(ttl=120, show_spinner="Fetching PRs from GitHub…")
def fetch_prs(username: str, start: str, end: str, status: str) -> list[dict]:
    """Use the GitHub search API via `gh` to pull authored PRs in a date range."""
    status_filter, date_field = _STATUS_QUERY.get(status, ("", "created"))
    query = f"type:pr author:{username} {date_field}:{start}..{end}"
    if status_filter:
        query += f" {status_filter}"

    prs: list[dict] = []
    page = 1
    per_page = 100

    while True:
        cmd = [
            "gh", "api", "search/issues",
            "-X", "GET",
            "-f", f"q={query}",
            "-f", f"per_page={per_page}",
            "-f", f"page={page}",
            "--jq", """.items | [.[] | {
                title: .title,
                number: .number,
                repo: .repository_url,
                created_at: .created_at,
                merged_at: .pull_request.merged_at,
                closed_at: .closed_at,
                labels: [.labels[].name],
                state: .state,
                user: .user.login,
                html_url: .html_url
            }]""",
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            st.error(f"GitHub API error: {result.stderr}")
            break
        batch = json.loads(result.stdout)
        if not batch:
            break
        prs.extend(batch)
        if len(batch) < per_page:
            break
        page += 1

    return prs


@st.cache_data(ttl=120, show_spinner="Fetching line stats via GraphQL…")
def fetch_line_stats(prs: tuple[tuple[str, int], ...]) -> dict[str, dict]:
    """Batch-fetch additions/deletions for PRs using the GraphQL API.

    *prs* is a tuple of (repo_full_name, pr_number) pairs.
    Returns {repo_full_name#number: {additions, deletions}}.
    """
    stats: dict[str, dict] = {}
    batch_size = 50  # keep query size reasonable
    pr_list = list(prs)

    for offset in range(0, len(pr_list), batch_size):
        chunk = pr_list[offset : offset + batch_size]
        parts: list[str] = []
        for idx, (repo, number) in enumerate(chunk):
            owner, name = repo.split("/", 1)
            alias = f"pr_{offset + idx}"
            parts.append(
                f'{alias}: repository(owner:"{owner}", name:"{name}") {{'
                f"  pullRequest(number:{number}) {{ additions deletions }}"
                f"}}"
            )
        query_body = "\n".join(parts)
        cmd = [
            "gh", "api", "graphql",
            "-f", f"query={{ {query_body} }}",
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            continue
        data = json.loads(result.stdout).get("data", {})
        for idx, (repo, number) in enumerate(chunk):
            alias = f"pr_{offset + idx}"
            node = (data.get(alias) or {}).get("pullRequest")
            if node:
                stats[f"{repo}#{number}"] = {
                    "additions": node.get("additions", 0),
                    "deletions": node.get("deletions", 0),
                }
    return stats


# ---------------------------------------------------------------------------
# PR categorisation
# ---------------------------------------------------------------------------

_DEP_AUTHORS = {"dependabot[bot]", "renovate[bot]", "depfu[bot]", "snyk-bot"}
_DEP_TITLE_RE = re.compile(
    r"bump |chore\(deps\)|update .+ to |upgrade .+ to |dependency|renovate|dependabot",
    re.IGNORECASE,
)
_DEP_LABELS = {"dependencies", "dependency", "deps", "renovate", "dependabot"}

_BUG_TITLE_RE = re.compile(r"\bfix\b|\bbug\b|\bhotfix\b|\bpatch\b|\bregress", re.IGNORECASE)
_BUG_LABELS = {"bug", "bugfix", "fix", "hotfix", "regression", "defect"}


def categorise(pr: dict) -> str:
    labels_lower = {l.lower() for l in pr.get("labels", [])}
    title = pr.get("title", "")
    user = pr.get("user", "")

    # Dependency / trivial
    if user in _DEP_AUTHORS:
        return "Dependency"
    if _DEP_TITLE_RE.search(title):
        return "Dependency"
    if labels_lower & _DEP_LABELS:
        return "Dependency"

    # Bug
    if _BUG_TITLE_RE.search(title):
        return "Bug Fix"
    if labels_lower & _BUG_LABELS:
        return "Bug Fix"

    return "Feature"


def repo_short_name(repo_url: str) -> str:
    """Extract 'owner/repo' from an API URL."""
    parts = repo_url.rstrip("/").split("/")
    return "/".join(parts[-2:]) if len(parts) >= 2 else repo_url


# ---------------------------------------------------------------------------
# Sidebar controls
# ---------------------------------------------------------------------------

default_user = get_logged_in_user()
_status_options = list(_STATUS_QUERY.keys())

# Read saved filter state from URL query params
qp = st.query_params
_qp_user = qp.get("user", default_user)
_qp_status = qp.get("status", _status_options[0])
_qp_from = qp.get("from", (date.today() - timedelta(days=30)).isoformat())
_qp_to = qp.get("to", date.today().isoformat())

with st.sidebar:
    st.header("Filters")
    username = st.text_input("GitHub username", value=_qp_user, key="user")
    status = st.selectbox(
        "PR status",
        options=_status_options,
        index=_status_options.index(_qp_status) if _qp_status in _status_options else 0,
        key="status",
    )
    today = date.today()
    col1, col2 = st.columns(2)
    with col1:
        start_date = st.date_input("From", value=date.fromisoformat(_qp_from), key="from")
    with col2:
        end_date = st.date_input("To", value=date.fromisoformat(_qp_to), key="to")

    fetch = st.button("🔄 Fetch PRs", type="primary", use_container_width=True)
    st.caption(f"🕐 Timezone: {st.context.timezone or 'UTC'}")

# Sync current widget values back to query params so they survive refresh
st.query_params.update({
    "user": username,
    "status": status,
    "from": start_date.isoformat(),
    "to": end_date.isoformat(),
})

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

browser_tz_name = st.context.timezone or "UTC"
browser_tz = ZoneInfo(browser_tz_name)

if not username:
    st.info("Enter a GitHub username in the sidebar to get started.")
    st.stop()

# Auto-fetch on first load, or when button is clicked
if fetch or "pr_data" not in st.session_state:
    raw = fetch_prs(username, start_date.isoformat(), end_date.isoformat(), status)
    if not raw:
        st.warning("No PRs found for the selected filters.")
        st.stop()

    _, date_field = _STATUS_QUERY.get(status, ("", "created"))
    for pr in raw:
        pr["category"] = categorise(pr)
        pr["repo"] = repo_short_name(pr["repo"])
        # Pick the right timestamp, convert UTC → browser timezone, then extract date
        if date_field == "merged" and pr.get("merged_at"):
            ts = pr["merged_at"]
        elif date_field == "closed" and pr.get("closed_at"):
            ts = pr["closed_at"]
        else:
            ts = pr["created_at"]
        utc_dt = pd.to_datetime(ts, utc=True)
        pr["date"] = utc_dt.astimezone(browser_tz).date()

    st.session_state["pr_data"] = raw

    # Fetch line-of-code stats via GraphQL
    pr_keys = tuple((pr["repo"], pr["number"]) for pr in raw)
    line_stats = fetch_line_stats(pr_keys)
    for pr in raw:
        key = f"{pr['repo']}#{pr['number']}"
        s = line_stats.get(key, {})
        pr["additions"] = s.get("additions", 0)
        pr["deletions"] = s.get("deletions", 0)
        pr["net"] = pr["additions"] - pr["deletions"]

    st.session_state["pr_data"] = raw

raw = st.session_state.get("pr_data", [])
if not raw:
    st.warning("No PRs found for the selected filters.")
    st.stop()

df = pd.DataFrame(raw)
df["date"] = pd.to_datetime(df["date"])

# ---------------------------------------------------------------------------
# KPI row
# ---------------------------------------------------------------------------

metric_mode = st.radio(
    "Metric",
    ["PR Count", "Lines of Code"],
    horizontal=True,
)
show_lines = metric_mode == "Lines of Code"

total = len(df)
cats = df["category"].value_counts()
repos = df["repo"].nunique()
total_add = int(df["additions"].sum())
total_del = int(df["deletions"].sum())
total_net = int(df["net"].sum())

if show_lines:
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Lines Added", f"+{total_add:,}")
    k2.metric("Lines Removed", f"-{total_del:,}")
    k3.metric("Net Lines", f"{total_net:+,}")
    k4.metric("Total PRs", total)
    k5.metric("Repos", repos)
else:
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Total PRs", total)
    k2.metric("Feature", int(cats.get("Feature", 0)))
    k3.metric("Bug Fix", int(cats.get("Bug Fix", 0)))
    k4.metric("Dependency", int(cats.get("Dependency", 0)))
    k5.metric("Repos", repos)

st.divider()

# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

_COLOR_MAP = {
    "Feature": "#636EFA",
    "Bug Fix": "#EF553B",
    "Dependency": "#00CC96",
}
_CAT_ORDER = {"category": ["Feature", "Bug Fix", "Dependency"]}

col_left, col_right = st.columns(2)

with col_left:
    st.subheader("By Day")
    if show_lines:
        daily = (
            df.groupby(["date", "category"])
            .agg(additions=("additions", "sum"), deletions=("deletions", "sum"))
            .reset_index()
        )
        daily["deletions"] = -daily["deletions"]
        daily["category"] = pd.Categorical(daily["category"], categories=_CAT_ORDER["category"], ordered=True)
        daily = daily.sort_values(["date", "category"])
        fig_daily = px.bar(
            daily.melt(
                id_vars=["date", "category"],
                value_vars=["additions", "deletions"],
                var_name="type",
                value_name="lines",
            ),
            x="date",
            y="lines",
            color="type",
            color_discrete_map={"additions": "#2CA02C", "deletions": "#D62728"},
            labels={"date": "Date", "lines": "Lines", "type": ""},
        )
    else:
        daily = (
            df.groupby(["date", "category"])
            .size()
            .reset_index(name="count")
        )
        fig_daily = px.bar(
            daily,
            x="date",
            y="count",
            color="category",
            category_orders=_CAT_ORDER,
            color_discrete_map=_COLOR_MAP,
            labels={"date": "Date", "count": "PRs", "category": "Category"},
        )
    fig_daily.update_layout(bargap=0.1, xaxis_tickformat="%b %d", legend_title_text="")
    st.plotly_chart(fig_daily, use_container_width=True)

with col_right:
    st.subheader("By Repository")
    if show_lines:
        by_repo = (
            df.groupby(["repo", "category"])
            .agg(additions=("additions", "sum"), deletions=("deletions", "sum"))
            .reset_index()
        )
        by_repo["deletions"] = -by_repo["deletions"]
        by_repo["category"] = pd.Categorical(by_repo["category"], categories=_CAT_ORDER["category"], ordered=True)
        by_repo = by_repo.sort_values(["repo", "category"])
        fig_repo = px.bar(
            by_repo.melt(
                id_vars=["repo", "category"],
                value_vars=["additions", "deletions"],
                var_name="type",
                value_name="lines",
            ),
            x="lines",
            y="repo",
            color="type",
            orientation="h",
            color_discrete_map={"additions": "#2CA02C", "deletions": "#D62728"},
            labels={"repo": "Repository", "lines": "Lines", "type": ""},
        )
    else:
        by_repo = (
            df.groupby(["repo", "category"])
            .size()
            .reset_index(name="count")
        )
        fig_repo = px.bar(
            by_repo,
            x="count",
            y="repo",
            color="category",
            category_orders=_CAT_ORDER,
            orientation="h",
            color_discrete_map=_COLOR_MAP,
            labels={"repo": "Repository", "count": "PRs", "category": "Category"},
        )
    fig_repo.update_layout(
        yaxis={"categoryorder": "total ascending"},
        legend_title_text="",
        height=max(350, len(df["repo"].unique()) * 28),
    )
    st.plotly_chart(fig_repo, use_container_width=True)

# ---------------------------------------------------------------------------
# Heatmap: repo × day
# ---------------------------------------------------------------------------

st.subheader("Activity Heatmap – Repo × Day")
if show_lines:
    heat = df.groupby(["repo", "date"])["net"].sum().reset_index(name="lines")
    heat_pivot = heat.pivot(index="repo", columns="date", values="lines").fillna(0)
    heat_label = "Net Lines"
    heat_scale = "RdBu"
else:
    heat = df.groupby(["repo", "date"]).size().reset_index(name="count")
    heat_pivot = heat.pivot(index="repo", columns="date", values="count").fillna(0)
    heat_label = "PRs"
    heat_scale = "Blues"

fig_heat = px.imshow(
    heat_pivot,
    labels=dict(x="Date", y="Repository", color=heat_label),
    color_continuous_scale=heat_scale,
    aspect="auto",
)
fig_heat.update_layout(height=max(300, len(heat_pivot) * 28))
st.plotly_chart(fig_heat, use_container_width=True)

# ---------------------------------------------------------------------------
# PR table
# ---------------------------------------------------------------------------

st.subheader("PR Details")
show_cats = st.multiselect(
    "Filter by category",
    options=["Feature", "Bug Fix", "Dependency"],
    default=["Feature", "Bug Fix", "Dependency"],
)
filtered = df[df["category"].isin(show_cats)].sort_values("date", ascending=False)
st.dataframe(
    filtered[
        ["date", "repo", "category", "title", "additions", "deletions", "net", "state", "html_url"]
    ].rename(
        columns={
            "date": "Merge Date" if status == "Merged" else "Date",
            "repo": "Repo",
            "category": "Category",
            "title": "Title",
            "additions": "+Lines",
            "deletions": "-Lines",
            "net": "Net",
            "state": "State",
            "html_url": "Link",
        }
    ),
    use_container_width=True,
    column_config={"Link": st.column_config.LinkColumn("Link")},
    hide_index=True,
)
