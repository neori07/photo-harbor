"""从文件名 / 文件夹名中提取可检索的关键词（完全离线）。

不依赖分词模型：先匹配一份常见的摄影题材词典，再按分隔符切分文件名。
中文文件夹名里没有分隔符时，词典命中 + 整段短词都能成为标签。
"""
from __future__ import annotations

import re
import unicodedata

MAX_TAG_LEN = 24

# 常见摄影 / 生活题材词典。匹配时按长度倒序，避免“海”抢先于“海边”。
LEXICON = [
    "毕业旅行", "亲子写真", "城市漫步", "产品摄影", "商业拍摄",
    "樱花", "红叶", "枫叶", "花海", "草原", "沙漠", "星空", "银河", "日落", "日出", "晚霞",
    "海边", "海滩", "沙滩", "海岛", "雪山", "雪景", "滑雪", "露营", "徒步", "登山", "自驾",
    "旅行", "旅游", "风景", "风光", "自然", "天空", "云海", "瀑布", "湖泊", "森林", "公园",
    "城市", "街拍", "建筑", "古建", "寺庙", "教堂", "桥梁", "夜景", "灯光", "烟花",
    "人像", "写真", "自拍", "合影", "情侣", "婚礼", "婚纱", "毕业", "宝宝", "亲子", "全家福",
    "宠物", "猫咪", "猫", "狗狗", "狗", "动物", "鸟", "花", "绿植", "植物",
    "美食", "咖啡", "蛋糕", "甜品", "面包", "火锅", "烧烤", "早餐", "午餐", "晚餐", "探店",
    "产品", "静物", "开箱", "室内", "家居", "办公", "会议", "文档", "截图", "海报",
    "素材", "背景", "纹理", "黑白", "胶片", "复古", "清新", "文艺", "极简",
    "春节", "新年", "圣诞", "生日", "万圣节", "音乐节", "演唱会", "展览", "博物馆",
    "机场", "车站", "酒店", "民宿", "校园", "公司", "家", "工作室", "咖啡馆", "书店",
]
LEXICON_EN = [
    "travel", "trip", "beach", "sunset", "sunrise", "portrait", "wedding", "food",
    "product", "architecture", "street", "night", "snow", "flower", "cat", "dog",
    "birthday", "christmas", "party", "concert", "museum", "office", "document",
    "screenshot", "wallpaper", "nature", "landscape", "city", "coffee", "cake",
    "selfie", "family", "baby", "pet", "forest", "mountain", "lake", "sea",
]

STOPWORDS = {
    "img", "image", "images", "dsc", "dscf", "dscn", "dcim", "photo", "photos", "pic",
    "pics", "picture", "pictures", "camera", "cam", "iphone", "ipad", "android", "screenshot",
    "screen", "shot", "copy", "edit", "edited", "final", "export", "exports", "output",
    "untitled", "new", "old", "temp", "tmp", "raw", "jpeg", "jpg", "png", "webp", "heic",
    "hdr", "panorama", "pano", "burst", "live", "thumb", "thumbnail", "preview",
    "微信", "图片", "照片", "相片", "素材", "截图", "屏幕截图", "相机", "原图", "副本",
    "未命名", "新建", "最终", "导出", "压缩", "备份", "精选", "修图", "相册", "旅行照片",
    "手机", "电脑", "壁纸", "头像", "封面", "文件", "文档",
}

# 图像编辑 / 复制 / 导出软件留在文件名里的痕迹词。这些是处理过程的标记，
# 不是照片内容，绝不能作为分类标签（如“拷贝”“已增强-NR”）。
EDIT_ARTIFACT_WORDS = {
    # 复制 / 备份
    "拷贝", "副本", "复件", "备份", "拷贝件", "copy", "copied",
    # AI 增强 / 修复 / 超分
    "已增强", "增强", "ai增强", "ai修复", "高清修复", "超分", "超清", "修复",
    "enhanced", "enhance", "upscaled", "restored",
    # 编辑 / 修图 / 调色
    "已编辑", "已修改", "已修图", "修图后", "修图", "调色后", "调色", "后期",
    "降噪", "去噪", "锐化", "磨皮", "美化", "处理", "edited", "retouched",
    # 增强类软件常见的缩写后缀（含降噪缩写 NR）
    "nr", "dnr", "nr增强", "denoise",
}
STOPWORDS.update(EDIT_ARTIFACT_WORDS)

DATE_RE = re.compile(
    r"(?<!\d)(?:19|20)\d{2}[-_.年]?(?:0?[1-9]|1[0-2])[-_.月]?(?:0?[1-9]|[12]\d|3[01])日?"
)
DATETIME_RE = re.compile(
    r"(?<!\d)(?:19|20)\d{2}[-_]?(?:0[1-9]|1[0-2])[-_]?(?:0[1-9]|[12]\d|3[01])"
    r"[-_ T]?(?:[01]\d|2[0-3])[-_:.]?[0-5]\d[-_:.]?[0-5]\d"
)
CAMERA_CODE_RE = re.compile(
    r"^(?:img|dsc|dscf|dscn|pxl|mvimg|gopr|dji|vid|photo|screenshot|screen[_ -]?shot)[-_ ]?\d+",
    re.IGNORECASE,
)
NUMERIC_RE = re.compile(r"^[\d\W_]+$")
EDGE_DIGITS_RE = re.compile(r"^\d+|\d+$")
WHITESPACE_RE = re.compile(r"\s+")
TOKEN_SPLIT_RE = re.compile(r"[\s_\-—–+.,，。、;；:：/\\|()（）\[\]【】{}<>《》\"'“”‘’!！?？@#$%^&*~`]+")

# 首尾粘连的编辑痕迹词（如“海边拷贝”“已增强NR海边”），按长度倒序避免“增强”抢在“已增强”前
_ARTIFACT_EDGE = "|".join(
    re.escape(w) for w in sorted(EDIT_ARTIFACT_WORDS, key=len, reverse=True)
)
ARTIFACT_PREFIX_RE = re.compile(r"^(?:" + _ARTIFACT_EDGE + r")", re.IGNORECASE)
ARTIFACT_SUFFIX_RE = re.compile(r"(?:" + _ARTIFACT_EDGE + r")$", re.IGNORECASE)


def normalize_tag(value: str) -> str:
    """清理用户输入 / 自动提取的标签。"""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.strip().lstrip("#＃").strip()
    text = WHITESPACE_RE.sub(" ", text)
    text = text.strip(" -_.,，。;；:：/\\|")
    if len(text) > MAX_TAG_LEN:
        text = text[:MAX_TAG_LEN].rstrip()
    return text


def _clean_token(token: str) -> str:
    token = unicodedata.normalize("NFKC", token).strip()
    token = DATE_RE.sub("", token)
    token = DATETIME_RE.sub("", token)
    token = CAMERA_CODE_RE.sub("", token)
    token = EDGE_DIGITS_RE.sub("", token)
    # 剥除首尾粘连的编辑痕迹词，避免“海边拷贝”“已增强NR”这类粘连词成为标签
    prev = None
    while prev != token:
        prev = token
        token = ARTIFACT_PREFIX_RE.sub("", token)
        token = ARTIFACT_SUFFIX_RE.sub("", token)
        token = token.strip(" -_.")
    return token


def _is_meaningful(token: str) -> bool:
    if not token or len(token) < 2:
        return False
    if NUMERIC_RE.match(token):
        return False
    if token.casefold() in STOPWORDS:
        return False
    # 纯英文 / 数字混合的技术串（哈希、序列号）不要
    if re.fullmatch(r"[A-Za-z0-9]{10,}", token) and not re.search(r"[aeiouAEIOU]", token):
        return False
    if re.fullmatch(r"[A-Za-z]{1,2}\d{3,}", token):
        return False
    if len(token) > MAX_TAG_LEN:
        return False
    # 至少包含一个汉字或两个英文字母
    if re.search(r"[\u3400-\u9fff]", token):
        return True
    return bool(re.search(r"[A-Za-z]{2,}", token))


def extract_keyword_tags(stem: str, rel_parts: list[str] | tuple[str, ...], limit: int = 8) -> list[str]:
    """返回按可信度排序的关键词标签。"""
    parts = [stem, *[p for p in rel_parts if p]]
    full_text = " ".join(unicodedata.normalize("NFKC", p) for p in parts)
    folded = full_text.casefold()

    found: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        tag = normalize_tag(value)
        key = tag.casefold()
        if not tag or key in seen:
            return
        if not _is_meaningful(tag):
            return
        seen.add(key)
        found.append(tag)

    # 1) 词典命中（长词优先）
    for word in sorted(LEXICON, key=len, reverse=True):
        if word.casefold() in folded:
            add(word)
    for word in sorted(LEXICON_EN, key=len, reverse=True):
        if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", folded):
            add(word)

    # 2) 分隔符切分
    for part in parts:
        cleaned_part = DATE_RE.sub(" ", part)
        cleaned_part = DATETIME_RE.sub(" ", cleaned_part)
        for raw in TOKEN_SPLIT_RE.split(cleaned_part):
            token = _clean_token(raw)
            if _is_meaningful(token):
                add(token)

    return found[:limit]


def extract_filename_tags(path_name: str, rel_parts: list[str], limit: int = 8) -> list[str]:
    stem = path_name.rsplit(".", 1)[0] if "." in path_name else path_name
    return extract_keyword_tags(stem, rel_parts, limit=limit)


def prune_artifact_tags(conn) -> int:
    """清理旧库里由编辑痕迹词产生的自动标签。

    只删 source != 'manual' 的痕迹标签；手动标签一律保留（用户可能刻意用这些词做标记）。
    同时清掉不再被任何照片引用的孤儿标签。返回删除的 photo_tags 行数。
    """
    artifacts = {word.casefold() for word in EDIT_ARTIFACT_WORDS}
    rows = conn.execute(
        """SELECT pt.photo_id, pt.tag_id, pt.source, t.name
           FROM photo_tags pt JOIN tags t ON t.id = pt.tag_id"""
    ).fetchall()
    removed = 0
    for row in rows:
        if row["source"] == "manual":
            continue
        name = unicodedata.normalize("NFKC", str(row["name"] or "")).strip().casefold()
        if name in artifacts:
            conn.execute(
                "DELETE FROM photo_tags WHERE photo_id = ? AND tag_id = ? AND source != 'manual'",
                (row["photo_id"], row["tag_id"]),
            )
            removed += 1
    # 清掉没有任何关联的孤儿标签
    conn.execute(
        """DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM photo_tags)
           AND id NOT IN (SELECT tag_id FROM folder_tags)"""
    )
    if removed:
        conn.commit()
    return removed
