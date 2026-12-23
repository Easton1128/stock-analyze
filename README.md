# stock-analyze
持仓风控分析

## 月检（低频模式）

底部“月检”页：填目标占比、允许偏离、每月成交上限、最短持有天数，每月填一次现价，页面算出偏离和可用现金的分配。全部在浏览器本机计算，不调用 AI。

- 只统计美元持仓；规则存在本机键 `pwrt_lowfreq`，会进备份文件，不会随 GitHub 同步上传。
- 只做算术，不下单，不是投资建议。
- 测试：`NODE_PATH=<含 jsdom 的 node_modules> node --test tests/lowfreq.test.cjs`
