# 跨领域开发组

[结果与限制](../../../docs/v3/跨域评测.md) · [逐题复核](../../../docs/v3/跨域复核.html)

dev 目录包含 87 个场景，F、M、R、J 各 12 题，分别测试钓鱼、矿井、村民、节日。每组 01 至 04 参考不同的玩家帖子，其余为自拟。X 组 15 题涉及多个任务，U 组 12 题检查边界，L 组 12 题要求在同一任务中接受后续更正。帖子只作为情境来源，中文改编会增加日期、数量或追问。知识依据请看 references 和 [冻结版本](wiki.json)。题面、判定点由开发者编写，尚未独立签核。

[检索核对表](targets.json) 中每项按主体、谓词以及可选的条件或对象定位。仅当列出的所有记录实际进入返回包时才记为命中。规则操作数、全部条件、引用质量和最终结论另行审核。没有静态检索评价目标的题目用空数组。两轮题只在检索诊断中拼接两条输入，工作台运行时真实分轮。开发样例用于修复，不能报告为未见过的测试集。

## 重跑检索与问答

先在独立工作区导入两个快照。新快照由下面的建图命令产生，也可导入本机 artifacts/v3/breadth/full.zip。以下命令使用项目 Python 环境，从项目根目录执行。输出应使用新目录，联网运行要求本机配置 ChatECNU。

```sh
data=evaluation/datasets/breadth
out=artifacts/v3/breadth-repeat
mkdir -p "$out"
base=$(python -c 'import json;print(json.load(open("evaluation/datasets/breadth/wiki.json"))["base"])')
new=$(python -c 'import json;print(json.load(open("evaluation/datasets/breadth/wiki.json"))["snapshot"])')
python scripts/probe_retrieval.py "$base" "$out/previous.json"
python scripts/probe_retrieval.py "$new" "$out/latest.json"
python scripts/check_crop_install.py artifacts/v3/breadth/full.zip "$out/fixed.json"
install_dir=$(python -c 'import json,sys;print(json.load(open(sys.argv[1]))["install"])' "$out/fixed.json")
python scripts/run_cases.py "$install_dir" "$out/fixed" "$data"/dev/*.json --online
python scripts/audit_cases.py "$out/fixed" "$new" "$data/dev" > "$out/answers.json"
python scripts/breadth_report.py "$out" "$out/复核.html"
```

批次内固定代码和图谱版本。开发报告另读取 before、after、verified、last 文件夹。after 的初版图谱 ID 来自 install.json。仅运行上述 fixed 批次也可独立出页。

## 从公开网页重建候选

```sh
python scripts/freeze_crop_pages.py "$out/wiki" The_Mines Skull_Cavern Friendship Egg_Festival Luau Flower_Dance Festival_of_Ice Stardew_Valley_Fair Strawberry Strawberry_Seeds Catfish Walleye Sturgeon Pufferfish Eel Tuna Sardine Red_Snapper Tilapia Largemouth_Bass Bream Shad \
  --reference The_Mines --reference Skull_Cavern --reference Friendship --reference Egg_Festival --reference Luau --reference Flower_Dance --reference Festival_of_Ice --reference Stardew_Valley_Fair
python scripts/build_crop_batch.py "$out/wiki" --base "$base" --export "$out/wiki.zip"
```

先比对抓到的 sources.json、assets.json 和 wiki.json 中的版本与哈希。重新抓取、别名变化或解析器更新都可能产生新的候选。仅允许被声明为参考文章的页面没有专属物品图标。图谱来源需单独审核。知识包不含早期测试用的 data/manifests 或历史快照。

## 保留组

[封存回执](sealed.json) 对应本机 artifacts/v3/breadth/sealed.zip。只提交哈希和生成程序，避免在查看开发题时打开保留题。重新生成会换一批题，不能复原原分组。

```sh
python scripts/reserve_cases.py "$new" "$out/new-reserve.zip"
```

生成器从当前候选中排除已收集问题字段里按别名能匹配的菜名，随机抽取 24 道不同料理。四类提问覆盖来源与材料、批量换算、未知存档与追问、指定原料缺口。模板、知识图谱与开发工作共享。题面未用于本轮开发或模型调用。答案来自同一张图，正式使用前应由独立人员回看原始 Wiki、检查同义题泄漏，复核错误答案后另存评分表。不能用图谱自产的标签证明图谱事实正确。
