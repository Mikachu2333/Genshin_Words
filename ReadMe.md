# 原神词库

为 Rime（小狼毫、鼠须管）和 Fcitx5 提供的原神中文词库。收录角色、NPC、地点、团体、技能、天赋、命之座、武器、圣遗物、材料、任务、成就、书籍和家具等名称，以及部分玩家惯用词。不收录千星奇域内容。

## 使用词库

- Rime：`yuanshen.dict.yaml`。
- Fcitx5：`yuanshen_fcitx5.txt`，按拼音生成，词组内音节以单引号分隔。

两个文件从同一份 Rime 源词库生成。手工注音与多音词的不同读音分别保留。

## 更新流程

需要 Python 3.12 及以上、Git、本项目的两个拼音程序，以及本地数据源：

| 项目 | 用途 | 默认位置 |
| --- | --- | --- |
| Snap.Metadata | 角色、技能、物品、成就和家具等中文字段 | `../Snap.Metadata` |
| Genshin_NPC_DATA | 导出 NPC、地点、称号、任务等词源 | `../Genshin_NPC_DATA` |
| GenshinData | NPC 提取程序读取的原始表与 TextMap | `../animegamedata2` |

### 默认一键提取到 `after_del.txt`

打开 `update_dictionary.py`，在文件顶部修改 4 个 commit id 常量（留空某一组可跳过对应来源）：

```python
SNAP_OLD_COMMIT = "5e1637c5169f"
SNAP_NEW_COMMIT = "d9252d4f44c7"
ANIME_OLD_COMMIT = "d54f6f0d42"
ANIME_NEW_COMMIT = "a311cd77d7"
```

保存后直接运行（默认走 `prepare` 子命令）：

```powershell
python update_dictionary.py
```

脚本会依次从 `Genshin_NPC_DATA` 和 `Snap.Metadata` 提取版本增量、清洗并合并，**提前相对 `yuanshen.dict.yaml` 及两份来源之间去重**后写入 `after_del.txt`，不会改动正式词库。常用可选参数可直接附在命令后（例如 `--names-only`、`--split-kinds`、`--rebuild`）。

人工修正完 `after_del.txt` 后，手动运行合并：

```powershell
python merge.py
```

### 分步子命令

`update_dictionary.py` 同时提供四个独立子命令（加上默认的 `prepare`），每个步骤只做自己的工作，不会顺带触发其他仓库或改动正式词库。

### 1. 单独清洗任意词表（正则 + 去重）

例如只对 `final_npc.txt`（或其他手动整理的文本）跑 `replace_self.py` 正则链、内部保序去重，并过滤 `yuanshen.dict.yaml` 里已收录的词条：

```powershell
python update_dictionary.py clean final_npc.txt -o .cache/npc_cleaned.txt
```

常用参数：

- `-i` / `--in-place`：原地写回单个输入文件。
- `--no-dict-filter`：不过滤正式词库中已有的词，只做正则清洗与自身去重。
- `--exclude <旧文件>`：按相同正则清洗参考文件并排除已有行（可多次指定）。
- `--exclude-raw <词表>`：按原文整行排除（可多次指定）。
- `--mode prose|name`：`prose` 走完整正文正则链（默认）；`name` 仅去标记与引号保留完整名称。
- `--max-length <N>`：可选将超过指定字数的新增词条分流到 `--over-length-output`（默认 `.cache/over_length.txt`）；不传则仅统计提示。

### 2. 单独从 Snap.Metadata 提取版本增量

不依赖 `Genshin_NPC_DATA` 或 `final_npc.txt`：

```powershell
python update_dictionary.py extract-metadata 5e1637c5169f d9252d4f44c7 -o after_del.txt
```

区分专名与剧情正文，减少人工审校噪音：

```powershell
# 只提取角色、技能、武器、圣遗物、材料、成就标题、家具名等命名字段
python update_dictionary.py extract-metadata 5e1637c5169f d9252d4f44c7 --names-only -o .cache/names.txt

# 提取全部字段，同时额外输出 after_del.names.txt 与 after_del.prose.txt
python update_dictionary.py extract-metadata 5e1637c5169f d9252d4f44c7 --split-kinds -o after_del.txt
```

仍兼容直接运行 `extract_words.py`（省略 commit 号时读取下方区间；历史快照缓存于 `.snapshots/<完整提交号>/`，强制重解包加 `--rebuild`）：

`git diff 5e1637c5169f..d9252d4f44c7`

### 3. 单独从 Genshin_NPC_DATA 提取并清洗

```powershell
# 调用 Genshin_NPC_DATA/build.py 后直接对产出的 final_npc.txt 做正则清洗与去重
python update_dictionary.py extract-npc d54f6f0d42 a311cd77d7 -o .cache/npc_cleaned.txt

# 跳过 build.py，直接清洗现成文件
python update_dictionary.py extract-npc --from-file final_npc.txt -o .cache/npc_cleaned.txt
```

### 4. 合并人工审校结果并更新双格式词库

审校完候选词表后，合并一个或多个文件（默认 `after_del.txt`）：

```powershell
python update_dictionary.py merge after_del.txt
python update_dictionary.py merge .cache/names.txt .cache/npc_cleaned.txt
```

或直接运行 `merge.py`：

```powershell
python merge.py
python merge.py --no-append   # 仅校验、去重并重新排序/同步 Fcitx5
```

合并时会自动检查：

- 所有词条均为纯汉字，去除完全重复行，同时保留同一词条的不同手工读音；
- 超过 10 字的检查仅针对**新增词条**，旧词库中已有的词条直接跳过保留；超出 10 字的新增词条不会自动入库，而是集中累积去重写入 `.cache/over_length.txt`（可用 `--over-length-output` 指定路径），方便手动决定是否加入（或审校后配合 `--allow-long` 合并）；
- 先在临时目录依次运行 `genshin_pinyin_sort.exe` 与 `genshin_pinyin_add.exe`，两份词库都生成成功后才原子替换正式文件。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `dict_io.py` | Rime 词典读写、纯汉字校验、整行去重与原子写入 |
| `replace_self.py` | 预编译正则规则表、正文清洗链与名称规范化 |
| `text_fields.py` | `Snap.Metadata` 字段映射表及命名/正文分类 |
| `extract_words.py` | `Snap.Metadata` 快照解包与增量提取 |
| `merge.py` | 合并词表、词长检查与双输入法词库原子发布 |
| `update_dictionary.py` | 一键入口（默认 `prepare`）与分步 CLI（`clean` / `extract-metadata` / `extract-npc` / `merge`） |

历史清理记录保存在 `reports/` 目录。

## 拼音配置与验证

`pinyin_rules.json` 维护字级、词级读音白名单及字级黑名单。生成程序按雾凇拼音字音权重筛选读音，默认门槛为每字最高权重的 0.1%，每字最多保留两个读音。规则格式、重建方式和数据来源见 [genshin_pinyin_add/README.md](genshin_pinyin_add/README.md)。

```powershell
python -m unittest discover -s tests -v
```

## 数据来源

感谢 Yap、BetterGI、Snap.Metadata、GenshinData 及相关维护者提供的数据。词库同时包含人工收录与修订的内容。
