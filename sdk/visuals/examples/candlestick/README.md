# Candlestick chart

A candle for each day: the box goes from the opening price to the closing price, and the line
through it from the lowest to the highest. A day that closed higher is hollow, one that closed
lower is filled. Moving averages are lines over the candles, and the volume is underneath.

**Fields.** Date, with each value and no grouping, and one measure each for Open, High, Low and
Close. Volume may stay empty. In the model, give each price the aggregation that is right for
your data: with one row a day, `avg`, `min` and `max` all give the price itself.

**One share at a time.** Add a slicer on the name of the share, or a filter. Without one the
chart shows the average price of all of them.

**Long histories.** When there is no room for every day, neighbouring days become one candle, and
the chart says how many. The moving averages are still of single days. A visual gets 1,000 rows
unless its row limit is raised: with more days than that, sort by date and raise the limit.

**Selecting.** Click a candle, or drag over several, and the rest of the dashboard is filtered to
those days. Click the same one again, or press Escape, to let go. With the keyboard: the arrow
keys move from candle to candle, and Enter selects.
