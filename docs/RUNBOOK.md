# 出了问题怎么办

平时什么都不用做。每一步都能在 GitHub 网页上完成；带“交给 AI”的，把那句话发给 Claude 或 Codex。

## 看到什么，是什么意思

| 你看到的 | 意思 | 你要做的 |
| --- | --- | --- |
| Issue「手机版自动更新出了问题」：这次没有更新 | 手机上还是上一版，别照旧信号操作。多半是行情源还没更新完 | 先等下一个时段，会自动再试，好了会自动关闭。超过一天：Actions → 上线手机版 → **Run workflow**。还不行：交给 AI“看这个 Issue 里的运行记录，找原因” |
| 运行页面写“程序出错” | 不是行情没到，是程序有错；手机上还是上一版 | 把那次运行的网址交给 AI |
| 手机上一直只有“正在打开……”一句 | 网页没有下载完 | 点那句里的“点这里重新打开” |
| 同一个 Issue：已经更新，但前瞻记录出了问题 | 页面是新的，可以看；当天的信号可能没有记下来 | 交给 AI，并告诉它先读本页。漏掉的一天不补 |
| 手机页写“过期了” | 又收盘了，新结果还没出来 | 等到第二天 |
| 手机页写“停更了”，却没有 Issue | 定时任务没有启动，所以没人提醒 | Actions → 上线手机版：有 **Enable workflow** 就先点它，再点 **Run workflow** |
| “说明”页写“旧记录核对不通过” | 前瞻记录被改过 | 不要让任何人直接改回去，按下面“记录坏了”做 |
| PR 上 tests 是红的 | 这个改动有问题 | 不要按 Merge |

## 新版有问题，回到上一版

1. 打开最近合并的那个 PR（Pull requests → Closed），按最下面的 **Revert**，再按 **Create pull request**。
2. 等 tests 变绿，按 **Merge**。大约 10 分钟后上线，手机上点“更新”或“刷新”。
3. 行情源当时没有数据的话，撤回也上不了线：会有提醒，过后按 **Run workflow**。

不要在以前的运行里点 Re-run。它用的是那天的旧代码，下一个时段又会变回来；只重跑上线那一步更糟：看过坏版本的手机认得时间，会一直显示坏版本，直到有更新的一版。

## 记录坏了

`journal`（前瞻记录）和 `research-ledger`（研究记录）每次上线后会备份，留 90 天（偶尔传不上去，那次的运行仍是绿色，找前后一次的就行）：Actions → 上线手机版 → 一次绿色的运行 → Artifacts → `records-backup`。先保存一份到电脑。恢复要强推，只有你明确同意才能做，交给 AI：

```bash
git fetch records.bundle 'refs/remotes/origin/*:refs/heads/restored/*'
git log --stat restored/journal            # 先看清楚丢了什么、是谁改的
git push --force origin restored/journal:journal                      # 前瞻记录坏了，只用这一句
git push --force origin restored/research-ledger:research-ledger      # 研究记录坏了，只用这一句
```

用一次普通提交改回去没有用：核对的是每一次提交，会一直报错。

## 永远不要

- 不要删除、改名、手工改 `journal` 和 `research-ledger`，也不要让 AI 补记漏掉的日子。
- 不要为了让页面更新而删掉测试，或放宽“最多缺 2 只”这类上线门槛。
- 不要把令牌、密码写进 Issue、PR、评论或发给 AI。仓库是公开的。
- 不要对别人开的 Issue 或 PR 评论 `@claude`，也不要合并别人开的 PR。
