"""The words an agent reads before it starts: server instructions, the guide
resource and the build_dashboard prompt. Kept plain and step by step so that a
small model can follow them."""

from __future__ import annotations

INSTRUCTIONS = """\
Opsis is a business intelligence tool. You can explore datasets, run queries and build dashboards.

How to work:
1. list_datasets, then describe_dataset for the dataset you need. Copy field refs \
(written dataset.field) exactly from its result. Never invent a field name.
2. To answer a question about the data, use run_query.
3. To build a dashboard: list_visuals with the dataset name gives a ready-made exampleItem for \
each visual, slicers included. Assemble items into a spec and call create_dashboard. Later \
changes go through get_dashboard then patch_dashboard with base_version.
4. When a call fails, read the "Problems" and "What to do" lines of the error and fix exactly \
those. A version_conflict means: get_dashboard again, then retry with the new version.
5. Dashboards you create are drafts. Publish only when the user asks. Always give the user the \
editUrl or viewUrl from the result.
6. Tables are linked by relationships: get_workspace_model lists them. A visual on one table may \
use the fields of the tables it reaches through them (describe_dataset lists those as \
dimensionsFromJoinedDatasets).
"""

# The reference part of the guide: words, the spec, items and filters. The in-app
# assistant uses it too, with steps of its own.
SPEC_GUIDE = """\
# Building dashboards in Opsis

## Words
- **Dataset**: a table of data, named in lower case (for example `gifts`).
- **Dimension**: a field to group or filter by (`gifts.fund`). A time dimension can take a grain \
(day, week, month, quarter, year, fiscal_month, fiscal_quarter, fiscal_year).
- **Measure**: a ready-made number (`gifts.total_amount`). Do not write aggregations yourself; \
pick a measure. If the one you need is missing, add it with patch_semantic_model.
- **Field ref**: always `dataset.field`. Take refs from describe_dataset.
- **Relationship**: links two tables, from the many side to the one side (`gifts.donor_id` to \
`donors.id`). A visual on gifts may group by `donors.region` through it. get_workspace_model \
lists the relationships. Where a row can have several values of a field (describe_dataset marks \
it `severalPerRow`), it counts once for each of them, so the parts can add up to more than the \
total.

## A dashboard spec
```json
{
  "specVersion": 2,
  "title": "Gifts overview",
  "layout": {"columns": 12, "rowHeight": 40},
  "filters": [],
  "items": [],
  "interactions": {"crossFilter": true}
}
```

## An item
```json
{
  "id": "bar_fund",
  "visual": "bar",
  "title": "Amount by fund",
  "position": {"x": 0, "y": 3, "w": 6, "h": 7},
  "dataset": "gifts",
  "bindings": {"category": ["gifts.fund"], "value": ["gifts.total_amount"]},
  "sort": [{"field": "gifts.total_amount", "dir": "desc"}],
  "limit": 10
}
```
- `id`: unique in the dashboard; letters, digits, `_` and `-`, starting with a letter.
- `visual` and the role names in `bindings` come from list_visuals. It also has the visuals this \
workspace has imported, which work the same way. Leave `visualVersion` out of a new item: Opsis \
fills in the newest version.
- `position`: grid cells. `x` 0 to 11, `x + w` at most 12, `y` counts rows downward. Items must \
not overlap. A good layout: KPI cards (w 3, h 3) across the top at y 0, two charts side by side \
(w 6, h 7) at y 3, a wide table (w 12, h 8) below.
- A time field with a grain: `{"field": "gifts.gift_date", "grain": "month"}`.
- `sort` may only name a field that is bound in the item.

## A filter
```json
{"id": "f_date", "type": "dateRange", "field": "gifts.gift_date", "label": "Gift date",
 "default": {"relative": "last_12_months"}}
```
`type` is `select`, `multiSelect`, `dateRange` or `search`. Filters are in a bar above every \
page. For a choice beside the visuals, use a slicer.

## A slicer
A slicer is an item: a control on the page that filters the visuals around it.
```json
{
  "id": "s_region",
  "visual": "slicer",
  "title": "Region",
  "position": {"x": 0, "y": 0, "w": 3, "h": 6},
  "bindings": {"field": ["donors.region"]},
  "slicer": {"type": "list"}
}
```
- `type`: `list`, `dropdown`, `tiles` (buttons, for a few values), `between` (a number field), \
`date` (a date field with no grain: a range of days) or `hierarchy` (1 to 6 fields, top level \
first). In the other types a date field needs a grain: `{"field": "gifts.gift_date", "grain": \
"fiscal_year"}` lists the financial years.
- It has no `dataset`. It filters every visual on its page that the model relates to its field, \
whatever table that visual reads: `donors.region` filters visuals of gifts and of donors, \
`gifts.fund` only those of gifts.
- `slicer` takes more options, such as `multi`, `search`, `default` (what is selected at first) \
and `scope` (`"dashboard"` to filter every page). list_visuals explains them.

## Edit interactions
`interactions.matrix` says what a selection in one item does to another: `filter` (also when the \
matrix says nothing), `highlight` (bar, pie and some imported visuals: the selected part \
stands out from the whole) or `none`. `{"s_region": {"kpi_total": "none"}}` leaves kpi_total \
alone whatever region is selected. To set the first one: `{"op": "add", "path": \
"/interactions/matrix", "value": {"s_region": {"kpi_total": "none"}}}`.

## Pages
A dashboard without `pages` is one page. With `"pages": [{"id": "p1", "title": "Overview"}, \
{"id": "p2", "title": "Detail"}]` it has tabs at the bottom; every item then says which page it is \
on (`"page": "p1"`), and each page has a grid of its own, starting at y 0. To give a dashboard its \
first pages, add `/pages` and the `page` of every item in one patch_dashboard call. To show a \
slicer on two pages, put one on each with the same field and the same `syncGroup`: they share one \
selection.

## Phones
`position` is for wide screens. A phone shows a page as one column by itself: a row of buttons for \
the filters and slicers, then the other items at full width, by `y` and then `x`. To change that, \
give an item a `phone` object: `order` (items that have one come first, the lowest at the top), \
`h` (its height in grid rows) or `hidden` (true leaves it out on phones). To put the item with \
index 2 first: `{"op": "add", "path": "/items/2/phone", "value": {"order": 0}}`.

"""

GUIDE = (
    SPEC_GUIDE
    + """\
## Steps
1. describe_dataset: note three to six fields that answer the user's question.
2. list_visuals with the dataset: copy an `exampleItem` for each visual you want; change `id`, \
`title`, `position` and the bindings.
3. create_dashboard with the whole spec. If it reports problems, fix each one at its path and \
call again.
4. Tell the user what you built and give them the `editUrl`.

## Changing a dashboard
get_dashboard gives the spec and its `version`. Call patch_dashboard with that version as \
`base_version`:
- add an item: `{"op": "add", "path": "/items/-", "value": { ...item... }}`
- change a title: `{"op": "replace", "path": "/items/0/title", "value": "New title"}`
- remove the item with index 2: `{"op": "remove", "path": "/items/2"}`
On `version_conflict`, call get_dashboard again and retry with the new version.

## Changing the model
get_workspace_model gives the tables, the relationships and the model's `version`; with \
`{"table": "gifts"}` it gives one table in full. Call patch_workspace_model with that version as \
`base_version`:
- link two tables: `{"op": "add", "path": "/relationships/gifts__donors", "value": {"from": \
{"table": "gifts", "columns": ["donor_id"]}, "to": {"table": "donors", "columns": ["id"]}}}` \
(`from` is the many side; the key in `to` should be unique). When both sides repeat, add \
`"cardinality": "many_to_many"`: `from` can then be grouped and filtered by the fields of `to`. \
For a table in between (memberships, with `person_id` and `program_id`), relate it to both \
many-to-one and give the one to people `"crossFilter": "both"`: people then group by programs
- add a measure: `{"op": "add", "path": "/tables/gifts/measures/avg_amount", "value": \
{"agg": "avg", "column": "amount", "label": "Average gift"}}`
validate_workspace_model checks a change without saving it. Tell the user about any `warnings`.
suggest_relationships proposes relationships with a confidence and the evidence, and applies \
nothing: add only the ones the user confirms.
"""
)


def build_dashboard_prompt(dataset: str, goal: str) -> str:
    about = f' that answers: "{goal}"' if goal else ""
    return f"""\
Build a dashboard from the Opsis dataset `{dataset}`{about}.

Work through these steps in order. Use the Opsis tools; do not guess field names.

1. Describe. Call describe_dataset with {{"dataset": "{dataset}"}}. Read its dimensions, \
measures and sample values. If it has no data, call trigger_refresh and wait with get_job_status.
2. Propose. Decide on four to six visuals: one to three KPI cards for the headline numbers, a \
chart over time if there is a time dimension, a comparison across the most useful category, and \
a table for detail. Tell the user the plan in two or three lines.
3. Assemble. Call list_visuals with {{"dataset": "{dataset}"}} and copy the exampleItem of each \
visual you chose. Give every item a unique id, a clear title, and a position on the 12-column \
grid that does not overlap any other item. If there is a time dimension, add a dateRange filter, \
or a date slicer when the user wants to choose on the page itself.
4. Create. Call create_dashboard with the title and the complete spec.
5. Fix. If the result is an error, change exactly what each problem's path points to, and call \
create_dashboard again. Repeat until it succeeds.
6. Check. Call run_query for one of the visuals to confirm the numbers look sensible.
7. Summarise. Tell the user what each visual shows and give them the editUrl. Say that the \
dashboard is a draft and offer to publish it.
"""
