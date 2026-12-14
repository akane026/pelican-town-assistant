# 回答能力回归集

这里保存 44 个场景。另复用 [上次对照](../contrast/cases) 的 H2、H3、H5、B5、V1，共 49 个场景。对同一问题换版本、补跑、追问或多次截取同一张图，都不增加场景数。

| 分组 | 数量 | 题目怎么来 | 如何核对 |
|---|---:|---|---|
| N + 旧题 | 8 | 3 个新帖子改编，5 个历史回归 | 比较同图谱版本的修改前后，保留失败 |
| P | 16 | 16 个不同的 Reddit 帖子，按帖中问题、讨论或玩法改编 | 同题直答和工作台，逐项查原文依据和结论 |
| E | 10 | 构造的边界题 | 信息不足、虚假前提、版本差异、日期切换、预留 |
| D | 4 | 构造的两轮对话，每题在同一个工作台任务内继续 | 逐轮检查，不可复用失效的数字 |
| I | 4 | 复用论坛真图，换了问题 | 分开核对框选候选、拒识和规则追问 |
| T | 7 | 分两次构造的迁移题，其中 T01 有两轮，T07 用于验证 T03 的日期修复 | 只看新题首次运行，计入失败 |

P 组的帖子链接写在逐题 JSON 的 source。为检验多个问题同时出现时能否答全，中文改编增设数量、品质、时间、对比口径或复合追问。P06 来自玩家分享，P10 将长期收益改为固定批次，P13 只取温室任务中的秋季包，P14 假设已买到种子。P02 和 P04、P03 和 P16 等共享领域。不能把不同帖子等同于独立知识点。开发者看到过核对点，未经人工盲审。

## 判定

- 逐项核对题设、结论、数字、来源和自相矛盾。漏关键条件、只给一半选项、结论与后文冲突，都不算答全。
- 缺参数的题以追问是否必要、是否指出需要补充的字段为准。没有依据时合理拒答单列。P15 即使安全拒答，也没有交付玩家想要的收益比较。
- 答全与检索命中、调用成功、目标覆盖分开。同一模型的校验意见只用于诊断。联网错误保留原始行，补跑另列。对照实验不拿修复后的最好一次冒充首次表现。
- I 组只输入已框选截图和问题。身份暂标来自玩家讨论。I02 与 I03 没写明任务名称，如果识别不清，应明确追问任务或只在明示假设下解释。图片不随仓库分发，按 attachment 取得原文件并放到 image.path 指向的位置，运行时检查字节哈希。

## 复测

下列命令从项目根目录执行。使用项目的 Python 环境、已导入的旧候选和已配置的 ChatECNU。工作台导入时生成独立安装目录。运行前请确认输出目录是新目录。脚本保留每次的代码哈希、问题、引用核对结果和模型调用信息。评测脚本只把问题或当前轮追问发给助手。

```sh
base=c2d7107958ffbd1fdab09de59e85a6005b7b6cbf648c3d89dfdaf189bb46de02
out=artifacts/v3/replay
cases=evaluation/datasets/reliability/cases
mkdir -p "$out"
python scripts/refresh_drinks.py "$base" "$out/drinks.zip"
python scripts/check_crop_install.py "$out/drinks.zip" "$out/install.json"
install_dir=$(python -c 'import json,sys;print(json.load(open(sys.argv[1]))["install"])' "$out/install.json")
snapshot=$(python -c 'import json,sys;print(json.load(open(sys.argv[1]))["snapshot"])' "$out/drinks.json")
python scripts/run_cases.py "$install_dir" "$out/agent" "$cases"/P*.json "$cases"/D*.json "$cases"/E*.json "$cases"/T*.json --online
python scripts/audit_cases.py "$out/agent" "$snapshot" "$cases" > "$out/answers.json"
python scripts/compare_players.py direct "$out/direct" "$cases"/P*.json --snapshot-id "$snapshot" --online
```

这是对当前代码和增量候选的再运行。原始 P 组对照使用旧快照。可用原版知识包和旧快照 ID 复现配置。服务端模型状态会变，结果不保证逐字一致。

## 独立复核

从单轮文本题中选完全相同的题组，先分别运行两种方法，再生成匿名评审表。评审者只接收“评审.md”。每道题的回答顺序随机，原文措辞仍可能透露方法。key.json 在评分结束后用于还原方法及记录哈希。下面的 P 组目录应只包含 P01 至 P16 的运行记录。可选的 --recovery 仅允许替换同一代码和快照下首次遇到 HTTP 429 的题，传入的文件也须先通过逐题审计。

```sh
python scripts/audit_cases.py "$out/direct" "$snapshot" "$cases" > "$out/direct.json"
python scripts/run_cases.py "$install_dir" "$out/agent-p" "$cases"/P*.json --online
python scripts/audit_cases.py "$out/agent-p" "$snapshot" "$cases" > "$out/agent-p.json"
python scripts/blind_review.py "$cases" "$out/direct.json" "$out/agent-p.json" "$out/review"
```
