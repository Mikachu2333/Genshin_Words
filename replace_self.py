"""文本正则清洗规则：清理格式标记、系统/战斗模板与标点，提取纯汉字候选词条。"""

import re

from dict_io import HAN_RUN, HAN_WORD

Rule = tuple[re.Pattern[str], str]


def _compile_rules(
    raw_rules: tuple[tuple[str, str], ...],
    flags: int = re.MULTILINE,
) -> tuple[Rule, ...]:
    return tuple((re.compile(pattern, flags), repl) for pattern, repl in raw_rules)


def _apply_rules(text: str, rules: tuple[Rule, ...]) -> str:
    for pattern, repl in rules:
        text = pattern.sub(repl, text)
    return text


# 需要各自单独成行的成对符号
PAIR_SYMBOLS: tuple[str, ...] = ("「」", "『』", "（）", "《》", "()")
_PAIR_PATTERNS: dict[str, re.Pattern[str]] = {
    symbol: re.compile(
        r"(.*){}(.*?){}(.*)".format(re.escape(symbol[0]), re.escape(symbol[1])),
        re.MULTILINE,
    )
    for symbol in PAIR_SYMBOLS
}

# 词条内部不允许出现的分隔符，一律切成换行
PUNCTUATION_PATTERN: str = r"[·—\-。：？，；、&！…『』「」《》（）・/~～\s]"
_PUNCTUATION_RE = re.compile(PUNCTUATION_PATTERN, re.MULTILINE)
_BLANK_LINES_RE = re.compile(r"\n{2,}")
_HTML_LINK_RE = re.compile(r"<[^>]*>|\{/?LINK[^}]*\}")
_BRACE_TAG_RE = re.compile(r"\{[^}]*\}")
_QUOTE_TRANSLATE = str.maketrans("", "", '「」『』《》"“”')

_NONE_CHINESE_RULES = _compile_rules(
    (
        # 如果一行内容不含中文，删除该行
        (r"^[\+A-Za-z0-9_',\|\*\"\[\]\{\};:\d\./\\\s-]+$", ""),
    )
)

_STYLE_RULES = _compile_rules(
    (
        # 删除 {LINK#S11155}...{/LINK}、颜色与斜体标记，内容改用书名号隔离
        (r"\{LINK#.*?\}(.*?)\{/LINK\}", r"『\1』"),
        (r"<color=#[0-9a-fA-F]{4,8}>(.*?)</color>", r"『\1』"),
        (r"<i>(.*?)</i>", r"『\1』"),
        # 上面几条可能导致重复的『』，压缩为单个
        (r"『『", "『"),
        (r"』』", "』"),
        # 参数占位符
        (r"\{PARAM#.*?\|.*?\}", ""),
        (r"\|\{param[^}]*\}秒?", ""),
        (r"\{param[^}]*\}", ""),
        # 删除星号（列表项标记），换成换行以免前后文粘在一起
        (r"\*+\s?", "\n"),
        # 删除 BOM
        (r"﻿", ""),
    )
)

_FIGHT_RULES = _compile_rules(
    (
        # 天赋数值表行形如「唤春角笛攻击间隔|{param3:F1}秒」，属于表格标签而非词条；
        # 仅匹配「第一个 { 之前就出现竖线」的行，避免误删含 {PARAM#...|...} 的正文。
        (r"^[^{\n]*\|.*$", ""),
    )
)

_CHAR_RULES = _compile_rules(
    (
        (r"^下落攻击·.*$", ""),
        (r"^元素战技·.*$", ""),
        (r"^元素爆发·.*$", ""),
        (r"^打开宝箱·.*$", ""),
        (r"^生命值低·.*$", ""),
        (r"^同伴生命值低·.*$", ""),
        (r"^倒下·.*$", ""),
        (r"^普通受击·.*$", ""),
        (r"^重受击·.*$", ""),
        (r"^加入队伍·.*$", ""),
        (r"^角色详细$", ""),
        (r"^角色故事.*$", ""),
        (r"^初次见面.*$", ""),
        (r"^闲聊·.*$", ""),
        (r"^下雨的时候.*$", ""),
        (r"^打雷的时候.*$", ""),
        (r"^下雪的时候.*$", ""),
        (r"^刮大风了.*$", ""),
        (r"^在沙漠的时候.*$", ""),
        # 问候标签本身没有内容，但对白常常以同样的词开头，因此只删整行
        (r"^早上好$", ""),
        (r"^中午好$", ""),
        (r"^晚上好$", ""),
        (r"^晚安$", ""),
        (r"^关于.*?自己·.*$", ""),
        (r"^关于我们·.*$", ""),
        (r"^有什么想要分享.*$", ""),
        (r"^感兴趣的见闻·.*$", ""),
        (r"^关于(.*?)…$", r"\1"),
        (r"^想要了解.*?·其.*$", ""),
        (r"^.*?的爱好….*$", ""),
        (r"^.*?的烦恼….*$", ""),
        (r"^喜欢的食物…$", ""),
        (r"^讨厌的食物…$", ""),
        (r"^收到赠礼·.*$", ""),
        (r"^生日…$", ""),
        (r"^突破的感受(?:·.*)?$", ""),
    )
)

_ITEM_RULES = _compile_rules(
    (
        (r"^洞天百宝·摆设图纸购买习得$", ""),
        (r"^捕捉获得$", ""),
        (r"^.*奇馈宝箱奖励$", ""),
        (r"^世界任务获取$", ""),
        (r"^限时活动获取$", ""),
        (r"^购买纪行·珍珠之歌获取$", ""),
        (r"^.*区域特产$", ""),
        (r"^素材$", ""),
        (r"^锻造用矿石$", ""),
        (r"^角色天赋素材$", ""),
        (r"^食物$", ""),
        (r"^食谱$", ""),
        (r"^食谱：(.*)$", r"\1"),
        (r"^步骤详实的食谱,记载着.*的制作方法。$", ""),
        (r"^食材$", ""),
        (r"^鱼饵$", ""),
        (r"^角色与武器培养素材$", ""),
        (r"^角色培养素材$", ""),
        (r"^武器突破素材$", ""),
        (r"^任务道具$", ""),
        (r"^消耗品$", ""),
        (r"^「(.*)」的种子$", r"\1"),
        (
            r"^通过「化种匣」获取的种子，富有活力，品质上佳，种植于.*?后，可在一段时间后生长为「.*?」。$",
            "",
        ),
        (r"^鱼$", ""),
        (r"^冒险道具$", ""),
        (r"^旋曜玉帛·其.*$", ""),
        (r"^鱼竿$", ""),
        (r"^小道具$", ""),
        (r"^图谱：(.*)$", r"\1"),
        (r"^.*掌握后，能复刻出(.*)。$", r"\1"),
        (r"^步骤详实的图纸，记载着(.*)的制作方法。\n使用后可进入制作界面查看。$", r"\1"),
        (r"^摆设图纸$", ""),
        (r"^\s?[\(（]test.*$", ""),
    )
)

_TEXT_LINE_RULES = _compile_rules(((r"\\n", "\n"),))

_NUM_RULES = _compile_rules(
    (
        (r"^在(.*)开启\d+个宝箱。$", r"\1"),
        (r"^在(.*)完成\d+个大世界限时挑战。$", r"\1"),
        (r"^点亮.*?区域中，(.*)的地图。$", r"\1"),
        (r"^解锁.*?区域中，(.*)所有传送锚点。$", r"\1"),
        (r"^解除.*?区域中，(.*)所有.*的封印。$", r"\1"),
        (r"^将.*?的.*?神像供奉至满级。$", ""),
        (r"^将(.*?)共建至满级。$", r"\1"),
        (r"^与其他玩家一同战胜(.*?)。$", r"\1"),
        # 任务名：剥掉「完成…」外壳，保留引号里的任务名本身
        (r"^完成「(.*?)」.*$", r"\1"),
        (r"集齐$", ""),
        (r"^\s*(?:序幕|间章)", ""),
        (r"^第[\d一二三四五六七八九十]{1,2}(?:首|幕|辑|回合|章|页|回)", ""),
        (r"^卷.*$", ""),
        (r"^附录页", ""),
        (r"^尾声", ""),
        (r"？？？", ""),
        (r"\?\?\?", ""),
        (r".*使用后可进入.*查看.*$", ""),
        (r".*步骤详实的.*?，记载着「(.*?)」的.*$", r"\1"),
    )
)

_PERCENT_RULES = _compile_rules(
    (
        # 序数残留（其一、之二…）：切分后独立成行时再删除
        (r"^(?:其之|其|之)[\d一二三四五六七八九十]{1,2}$", ""),
        # 增益与战斗描述模板
        (r"^.*伤害(?:额外)?提升.*$", ""),
        (r"^[\d.]+[%点秒]?$", ""),
        (r"^点$", ""),
        (r"^持续[\d\.]+秒$", ""),
        (r"^(暴击伤害|攻击力|暴击率)提高$", ""),
        (r"^并为装备者恢复$", ""),
        (r"^点元素能量$", ""),
        (r"^每[\d\.]+秒至多.*$", ""),
        (r"^每[\d\.]+秒.*$", ""),
        (r"^施放.*?后的[\d\.]+秒内.*$", ""),
        (r"^.*队伍后台.*$", ""),
        (r"^.*元素抗性.*$", ""),
        (r"^.*众人$", ""),
        (r"^.*降低[\d\.]+%.*$", ""),
        (r"^.*攻击力提升.*$", ""),
        (r"^.*通过这种.*$", ""),
        (r"^.*角色周围.*$", ""),
        (r"^.*反应造成的.*$", ""),
        (r"^.*上述效果.*$", ""),
        (r"^.*触发燃烧.*$", ""),
        (r"^.*元素精通.*$", ""),
        (r"^.*触发元素反应.*$", ""),
        (r"^.*该效果.*$", ""),
        (r"^.*造成的伤害.*$", ""),
        (r"^.*元素能量上限.*$", ""),
        (r"^.*上限提高.*$", ""),
        (r"^.*无法叠加.*$", ""),
        (r"^.*此效果.*$", ""),
        (r"^.*角色触发.*$", ""),
        (r"^.*元素伤害.*$", ""),
        (r"^.*段伤害.*$", ""),
        (r"^.*队伍中的.*$", ""),
        (r"^.*充能效率.*$", ""),
        (r"^.*将在敌人.*$", ""),
        (r"^效果$", ""),
        # 单字行基本是切分残渣，词典不收录单字词条
        (r"^.{1}$", ""),
        (r"^.*装备者.*$", ""),
        (r"^.*命之座激活.*$", ""),
        (r"^.*的命星$", ""),
        (r"^.*激活素材.*$", ""),
        (r"^.*暴击.*$", ""),
        (r"^.*消耗一层.*$", ""),
        (r"^.*效果与.*$", ""),
        (r"^.*同时存在时.*$", ""),
        (r"^.*秒内.*$", ""),
        (r"^.*特殊元素战技.*$", ""),
        (r"^.*冷却时间.*$", ""),
        (r"^.*点攻击力.*$", ""),
        (r"^.*提升值.*$", ""),
        (r"^.*元素范围伤害.*$", ""),
        (r"^.*恢复\d+点元素能量.*$", ""),
        (r"^至多.*?次$", ""),
        (r"^的位置$", ""),
        (r"^此外$", ""),
        (r"^队伍的$", ""),
        (r"^当前生命值提升或降低时$", ""),
        (r"^施放元素.*?时$", ""),
        (r"^持有\d+层时$", ""),
        (r"^该角色获得$", ""),
        (r"^普通攻击造成的$", ""),
        (r"^攻击速度提升$", ""),
        (r"^造成真实伤害$", ""),
        (r"^触发上述元素反应.*?时$", ""),
        (r"^恢复\d+点体力$", ""),
        (r"^并额外恢复.*?$", ""),
        (r".*?元素微粒$", ""),
        (r"^进行重击时$", ""),
        (r"^供奉至满级$", ""),
        (r"^启动$", ""),
        (r"^名称$", ""),
        (r"^称号$", ""),
        (r"^观察", ""),
        (r"^调查", ""),
        (r"^查看", ""),
        (r"^等待.*$", ""),
        (r"^购买.*$", ""),
        (r"^生日$", ""),
        (r"^故事$", ""),
        (r"^处于$", ""),
        (r"^中时$", ""),
        (r"^状态$", ""),
        (r"^状态下时$", ""),
        (r"^元素战技$", ""),
        (r"^元素能量$", ""),
        (r"^施放元素战技$", ""),
        (r"^将获得$", ""),
        (r"^使其进行的$", ""),
        (r"^不消耗体力$", ""),
        (r"^将会提升$", ""),
        (r"^并为其恢复生命值$", ""),
        (r"^征讨领域$", ""),
        (r"^深境螺旋中无效$", ""),
        (r"^对受到月矩力影响的部分小动物$", ""),
        (r"^下坠期间伤害$", ""),
        (r"^低空$", ""),
        (r"^高空坠地冲击伤害$", ""),
        (r"^重击$", ""),
        (r"^模式下$", ""),
        (r"^模式$", ""),
        (r"^不处于$", ""),
        (r"^模式下时$", ""),
        (r"^从空中下坠冲击地面$", ""),
        (r"^下落攻击$", ""),
        (r"^攻击下落路径上的敌人$", ""),
        (r"^并在落地时.*?伤害$", ""),
        (r"^.*点按冲刺.*$", ""),
        (r".*?施放元素战技$", ""),
        (r"^的技能等级提高\d+级$", ""),
        (r"^至多提升至\d+级$", ""),
    )
)


def delete_none_chinese(text: str) -> str:
    return _apply_rules(text, _NONE_CHINESE_RULES)


def delete_style(text: str) -> str:
    return _apply_rules(text, _STYLE_RULES)


def delete_fight(text: str) -> str:
    return _apply_rules(text, _FIGHT_RULES)


def delete_chars(text: str) -> str:
    """删除角色资料、语音标题等模板。"""
    return _apply_rules(text, _CHAR_RULES)


def delete_items(text: str) -> str:
    return _apply_rules(text, _ITEM_RULES)


def replace_text_line(text: str) -> str:
    return _apply_rules(text, _TEXT_LINE_RULES)


def delete_num(text: str) -> str:
    return _apply_rules(text, _NUM_RULES)


def collapse_blank_lines(text: str) -> str:
    return _BLANK_LINES_RE.sub("\n", text)


def keep_han_entries(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if HAN_WORD.fullmatch(line))


def split_pair(symbol: str, text: str) -> str:
    pattern = _PAIR_PATTERNS.get(symbol)
    if pattern is None:
        pattern = re.compile(
            r"(.*){}(.*?){}(.*)".format(re.escape(symbol[0]), re.escape(symbol[1])),
            re.MULTILINE,
        )
    return pattern.sub(r"\1\n\2\n\3", text)


def replace_to_newline(text: str) -> str:
    for symbol in PAIR_SYMBOLS:
        while True:
            split_text = split_pair(symbol, text)
            if split_text == text:
                break
            text = split_text
    return _PUNCTUATION_RE.sub("\n", text)


def replace_percent(text: str) -> str:
    return _apply_rules(text, _PERCENT_RULES)


def plain_text(text: str) -> str:
    text = text.replace("\\n", "\n")
    text = _HTML_LINK_RE.sub("", text)
    return _BRACE_TAG_RE.sub(" ", text)


def clean_name_text(text: str) -> list[str]:
    """名称规范化：移除标记与排版引号，保留「慈爱」的教导这类完整名称，过滤单字。"""
    cleaned = plain_text(text).translate(_QUOTE_TRANSLATE)
    return [word for word in HAN_RUN.findall(cleaned) if len(word) >= 2]


def clean_prose_text(text: str) -> str:
    """对正文文本套用完整正则清洗链，返回逐行纯汉字结果。"""
    text = delete_none_chinese(text)
    # 表格行要在 delete_style 删掉 |{param…} 之前识别，否则只剩表头文字
    text = delete_fight(text)
    text = delete_style(text)
    text = delete_chars(text)
    text = delete_items(text)
    text = replace_text_line(text)
    text = delete_num(text)
    text = replace_to_newline(text)
    text = replace_percent(text)
    text = delete_none_chinese(text)
    text = replace_to_newline(text)
    return keep_han_entries(collapse_blank_lines(text))


def clean_text_lines(text: str, mode: str = "prose") -> list[str]:
    """把一段文本按指定模式（prose / name）清洗并切分为纯汉字词条行。"""
    if mode == "name":
        return clean_name_text(text)
    if mode == "prose":
        return clean_prose_text(text).splitlines()
    raise ValueError(f"不支持的清洗模式：{mode!r}（可选：prose、name）")
