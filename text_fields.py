"""每个 JSON 文件从哪些字段取游戏文本，并按命名字段与普通正文分类。

键是相对 `Genshin/CHS` 的文件路径 glob，值是字段表达式：

- `Name`：根对象的 `Name` 字段
- `SkillDepot.Skills[].Name`：逐层下钻，`[]` 表示遍历该层的数组
- `*`：遍历该层对象的全部值（按 JSON 中的顺序）

同一文件可以列出多条表达式，按顺序取值。没有列出的文件不参与取词，
图标名、时间、版本号、内部 ID 这类字段本来就不该进词典。
改动这张表后需要重跑 `extract_words.py`；快照可以直接复用，不必加 `--rebuild`。
"""

from collections.abc import Iterator
import json
from pathlib import Path
import re
from typing import Any

TOKENS = re.compile(r"[^.\[\]]+|\[\]")

# 角色文件的字段在 120 多个 ID 文件之间共用一份，单独抽出来
AVATAR_TEXT_FIELDS: tuple[str, ...] = (
    "Name",
    "Description",
    "FetterInfo.Title",
    "FetterInfo.Detail",
    "FetterInfo.ConstellationBefore",
    "FetterInfo.ConstellationAfter",
    "FetterInfo.VisionBefore",
    "FetterInfo.VisionAfter",
    "FetterInfo.VisionOverrideLocked",
    "FetterInfo.VisionOverrideUnlocked",
    "FetterInfo.Native",
    "FetterInfo.Fetters[].Title",
    "FetterInfo.Fetters[].Context",
    "FetterInfo.FetterStories[].Title",
    "FetterInfo.FetterStories[].Context",
    "Costumes[].Name",
    "Costumes[].Description",
    "NameCard.Name",
    "NameCard.Description",
    "SkillDepot.Skills[].Name",
    "SkillDepot.Skills[].Description",
    "SkillDepot.Skills[].SpecialDescription",
    "SkillDepot.Skills[].Proud.Descriptions[]",
    "SkillDepot.EnergySkill.Name",
    "SkillDepot.EnergySkill.Description",
    "SkillDepot.EnergySkill.SpecialDescription",
    "SkillDepot.EnergySkill.Proud.Descriptions[]",
    "SkillDepot.Inherents[].Name",
    "SkillDepot.Inherents[].Description",
    "SkillDepot.Inherents[].Proud.Descriptions[]",
    "SkillDepot.SpecialSkills[].Name",
    "SkillDepot.SpecialSkills[].Description",
    "SkillDepot.Talents[].Name",
    "SkillDepot.Talents[].Description",
    "SkillDepot.Talents[].SpecialDescription",
    "TraceEffect.Name",
    "TraceEffect.Description",
)

TEXT_FIELDS: dict[str, tuple[str, ...]] = {
    # 角色：名称、介绍、好感故事、命座、天赋技能、装扮、名片
    "Avatar/*.json": AVATAR_TEXT_FIELDS,
    # 成就与成就分类
    "Achievement.json": ("[].Title", "[].Description"),
    "AchievementGoal.json": ("[].Name",),
    # 章节
    "Chapter.json": ("[].Number", "[].Title", "[].ImageTitle"),
    # 合成配方
    "Combine.json": ("[].EffectDescription",),
    # 图鉴展示物（饮品等）
    "DisplayItem.json": ("[].Name", "[].Description", "[].TypeDescription"),
    # 尘歌壶家具、套装、分类
    "Furniture.json": ("[].Name", "[].Description", "[].SourceTexts[]"),
    "FurnitureSuite.json": ("[].Name", "[].Description"),
    "FurnitureType.json": ("[].Name", "[].Name2"),
    # 卡池
    "GachaEvent.json": ("[].Name",),
    # 高难挑战排期
    "HardChallengeSchedule.json": ("[].Name",),
    # 超链接词
    "HyperLinkName.json": ("[].Name", "[].Description"),
    # 材料、怪物
    "Material.json": (
        "[].Name",
        "[].Description",
        "[].TypeDescription",
        "[].EffectDescription",
    ),
    "Monster.json": ("[].Name", "[].Title", "[].Description", "[].Affixes[]"),
    # 名片、头像
    "NameCard.json": ("[].Name", "[].Description", "[].SpecialDescription"),
    "ProfilePicture.json": ("[].Name",),
    # 圣遗物
    "Reliquary.json": ("[].Name", "[].Description"),
    "ReliquarySet.json": ("[].Name", "[].Descriptions[]"),
    # 深境螺旋
    "TowerFloor.json": (
        "[].Descriptions[]",
        "[].FirstDescriptions[]",
        "[].SecondDescriptions[]",
    ),
    "TowerLevel.json": (
        "[].FirstGadget.Name",
        "[].FirstGadget.Description",
        "[].SecondGadget.Name",
        "[].SecondGadget.Description",
        "[].FirstWaves[].Description",
        "[].FirstWaves[].Monsters[].Affixes[].Name",
        "[].FirstWaves[].Monsters[].Affixes[].Description",
        "[].SecondWaves[].Description",
        "[].SecondWaves[].Monsters[].Affixes[].Name",
        "[].SecondWaves[].Monsters[].Affixes[].Description",
    ),
    "TowerSchedule.json": ("[].BuffName", "[].Descriptions[]"),
    # 武器
    "Weapon.json": (
        "[].Name",
        "[].Description",
        "[].Affix.Name",
        "[].Affix.Descriptions[].Description",
    ),
}

# 名称字段：提取时保留完整名称（仅移除排版引号与标记），不按正文对白规则切碎
NAME_FIELDS: dict[str, tuple[str, ...]] = {
    "Achievement.json": ("[].Title",),
    "AchievementGoal.json": ("[].Name",),
    "Chapter.json": ("[].Title", "[].ImageTitle"),
    "DisplayItem.json": ("[].Name",),
    "Furniture.json": ("[].Name",),
    "FurnitureSuite.json": ("[].Name",),
    "FurnitureType.json": ("[].Name", "[].Name2"),
    "GachaEvent.json": ("[].Name",),
    "HardChallengeSchedule.json": ("[].Name",),
    "HyperLinkName.json": ("[].Name",),
    "Material.json": ("[].Name",),
    "Monster.json": ("[].Name", "[].Title", "[].Affixes[]"),
    "NameCard.json": ("[].Name",),
    "ProfilePicture.json": ("[].Name",),
    "Reliquary.json": ("[].Name",),
    "ReliquarySet.json": ("[].Name",),
    "TowerLevel.json": (
        "[].FirstGadget.Name",
        "[].SecondGadget.Name",
        "[].FirstWaves[].Monsters[].Affixes[].Name",
        "[].SecondWaves[].Monsters[].Affixes[].Name",
    ),
    "TowerSchedule.json": ("[].BuffName",),
    "Weapon.json": ("[].Name", "[].Affix.Name"),
}

AVATAR_NAMES: frozenset[str] = frozenset(
    field for field in AVATAR_TEXT_FIELDS if field == "Name" or field.endswith(".Name")
) | frozenset(
    {
        "FetterInfo.Title",
        "FetterInfo.Native",
        "FetterInfo.ConstellationBefore",
        "FetterInfo.ConstellationAfter",
    }
)


def field_kind(relative: str, expression: str) -> str:
    """区分命名字段（name）与描述/故事等正文（prose）。"""
    if relative.startswith("Avatar/"):
        return "name" if expression in AVATAR_NAMES else "prose"
    if expression in NAME_FIELDS.get(relative, ()):
        return "name"
    return "prose"


def field_values(node: Any, expression: str) -> Iterator[tuple[str, str]]:
    """返回值及具体数组下标，方便定位原始记录。"""

    def walk(value: Any, tokens: list[str], location: str) -> Iterator[tuple[str, str]]:
        if not tokens:
            if isinstance(value, str) and value.strip():
                yield value, location
            return
        head, *tail = tokens
        if head == "[]" and isinstance(value, list):
            for index, item in enumerate(value):
                yield from walk(item, tail, f"{location}[{index}]")
        elif head == "*" and isinstance(value, dict):
            for key, item in value.items():
                yield from walk(item, tail, f"{location}.{key}")
        elif isinstance(value, dict) and head in value:
            yield from walk(value[head], tail, f"{location}.{head}")

    yield from walk(node, TOKENS.findall(expression), "$")


def metadata_records(metadata: Path) -> Iterator[tuple[str, str, str]]:
    """遍历 Snap.Metadata 快照目录，产出 (text, kind, source_location)。"""
    root = metadata / "Genshin" / "CHS"
    if not root.is_dir():
        raise ValueError(f"找不到元数据目录：{root}")
    for pattern, fields in TEXT_FIELDS.items():
        paths = sorted(root.glob(pattern))
        if not paths:
            raise ValueError(f"元数据文件缺失：{root / pattern}")
        for path in paths:
            relative = path.relative_to(root).as_posix()
            data = json.loads(path.read_text(encoding="utf-8"))
            for expression in fields:
                kind = field_kind(relative, expression)
                for text, location in field_values(data, expression):
                    yield text, kind, f"Snap.Metadata/{relative}:{location}"
