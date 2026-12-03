# Hex Mayhem public data

供个人桌面助手使用的离线聚合统计。仅包含公开汇总数据、独立采集器、测试和英雄别名；不含玩家身份、对局记录、应用设置或凭据。

客户端下载 `manifest.json`，再读取其中以 SHA-256 命名的数据文件，并校验内容、版本和样本。采集失败不会替换已发布清单。GitHub Actions 每两天更新一次，也可手动运行；403/429 直接停止，不重试绕过。

## 来源与口径

- [czgreat/aramhex-data](https://github.com/czgreat/aramhex-data)：国服常规模式；遵循源数据 [CC BY-NC 4.0](https://github.com/czgreat/aramhex-data/blob/main/LICENSE)，保留署名，仅限非商业使用。终局持有、排除干扰后的成装、命运之武器首件和核心路线分别保存，分母不混用。
- [OP.GG ARAM: Mayhem](https://op.gg/lol/modes/aram-mayhem)：global / all，核心路线、开局组合、鞋子及单件汇总。保留外服场次和原始胜率，不与国服场次相加。仅保存数值统计，不复制网页、说明文案或图片。
- 装备图标、名称与其他游戏资产权利属于 Riot Games、腾讯及相应权利人。

当前国服上游只发布全体装备统计。前 5% 的英雄/海克斯表不等同于高分装备路线；缺失时 `high` 为 `null`。完成路线的胜率受对局时长和幸存者偏差影响，不代表购买某件装备的因果收益。归一化后重复路线只保留首条，避免重叠样本重复计数。

外服路线估算以国服单件先验作 k=250 收缩，原始场次/胜率始终保留；国服路线用 k=300 英雄基线收缩。出门组合只用独立开局统计，绝不从终局持有推造。

## 复现

```sh
python -m unittest discover -p 'test_*.py'
python build.py --champions champions.json --source .cache/cn --opgg-cache .cache/opgg --refresh --opgg --require-full --output .output
```

发布要求同补丁、已知装备 ID、有效胜率/样本，且至少 95% 英雄同时覆盖装备持有统计和外服路线。使用单连接、每次请求至少间隔 0.7 秒。`--reuse-opgg` 只用于人工恢复同一轮采集；定时任务每次重新采集。
