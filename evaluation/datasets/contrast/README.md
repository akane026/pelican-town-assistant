# 玩家问题对照

这是探索性回归集。每份 JSON 保留原帖、中文改编、核对点。B 组用于诊断，H 组在修复后分批加入，V 组使用论坛原图的归一化选框。开发者已经看过这些题，之后只能作为回归集。B2 与旧 X5 共用原帖，V4 与旧图片 45287.img 字节相同。后两项单列。

图片不随仓库分发。将各题 attachment 对应的原始文件保存为 image.path 所指位置，保持原始字节，运行时核对 SHA-256。V1、V3 的候选来自论坛跟帖，V2、V4、V5 检查未知物品是否拒识。V1、V2 另查换季对已请求料理的影响，V3、V4 查雨天能否找到垃圾熊，V5 查料理次数与期限。不得把候选当作人工确认。

## 复现方式

从项目根目录执行。使用已配置 ChatECNU 的虚拟环境、同一份候选快照和独立新目录。以下命令会发起真实模型调用，直接回答和图谱单次取证都不读取评分要点。原文组和图谱组在仓库本地读取已导入的快照。工作台用干净的临时安装。

```sh
py=.venv-repro/bin/python
cases=evaluation/datasets/contrast/cases
out=artifacts/v3/paired-new
mkdir -p "$out"
"$py" scripts/check_crop_install.py output/knowledge/quality/wiki.zip "$out/install.json"
install_dir=$("$py" -c 'import json,sys; print(json.load(open(sys.argv[1]))["install"])' "$out/install.json")
sid=$("$py" -c 'import json,sys; print(json.load(open(sys.argv[1]))["first"]["snapshot_id"])' "$out/install.json")
"$py" scripts/compare_players.py direct "$out/direct" --online --snapshot-id "$sid" "$cases"/*.json
for method in text graph; do
  "$py" scripts/compare_players.py "$method" "$out/$method" --online --snapshot-id "$sid" "$cases"/B*.json "$cases"/H*.json
done
for casefile in "$cases"/*.json; do
  "$py" scripts/workbench_case.py "$install_dir" "$casefile" "$out/repeat/$(basename "$casefile")"
done
"$py" scripts/audit_players.py "$out" "$install_dir" --exclude B2 V4 > "$out/summary.json"
```

核查程序只检查配对、证据来源、选区和运行信息。内容按全部主问及追问逐项核查。漏答、数值错误、关键依据虚构或同一结论前后冲突均不计完整。提取候选、拒识、回答规则分开核查。运行状态不参与内容判分。若仅复测部分题，使用只含对应清单的 --cases 目录并调整排除项。程序不覆盖已有运行记录。

本次实验的原文组在别名调整后重跑了受影响题目，H4、H5 同放在 text2 目录。本地复查时在 audit_players.py 命令中增加 `--text-updates B1 B2 H3 H4 H5`。初始结果保留。统一版的各题来自 repeat，之前的首测和中间失败仅供诊断。
