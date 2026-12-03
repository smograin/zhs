"""智慧树自动播放 - 本地题库解析与查找

从 answer.docx 解析出结构化题库，生成 answer_bank.json，
并提供按题目内容模糊匹配查找答案的功能。

answer.docx 结构:
  第X章
  1                          ← 题号
  【判断题】 (1分)            ← 题型
  体育运动是……               ← 题干文本
   A.                        ← 选项字母
  对                         ← 选项内容
   B.
  错
  正确
  本题总得分1分
  参考答案：B                 ← 答案字母

实际测试时选项顺序是随机的，所以查找逻辑：
  1. 用题干文本做模糊匹配找到 docx 中的原题
  2. 取出原题的「参考答案字母 → 选项内容」映射
  3. 遍历实际测试的选项，找到内容匹配的选项字母
"""
import json, re, logging, os
from pathlib import Path
from docx import Document

log = logging.getLogger("zhihuishu")

# ── 路径 ──
BASE_DIR = Path(__file__).parent
DOCX_PATH = BASE_DIR / "answer.docx"
BANK_PATH = BASE_DIR / "answer_bank.json"


# ═════════════════ docx → 结构化题库 ═════════════════

def _norm(text: str) -> str:
    """标准化文本：去空格/换行/特殊空格，便于比较。"""
    return text.replace("\xa0", "").replace(" ", "").replace("\n", "").replace("\r", "").strip()


def parse_answer_docx(docx_path: Path = DOCX_PATH) -> list[dict]:
    """解析 answer.docx，返回题目列表。

    每题:
    {
        "chapter": "第一章",
        "number": 1,
        "type": "判断题",
        "question": "题干文本",
        "options": [{"letter": "A", "text": "选项内容"}, ...],
        "answer": ["A"],           # 参考答案字母列表
        "answer_texts": ["对"],    # 参考答案对应的选项内容列表（用于内容匹配）
    }
    """
    doc = Document(str(docx_path))
    paragraphs = [p.text for p in doc.paragraphs]

    questions = []
    chapter = ""
    i = 0
    total = len(paragraphs)

    # 用于识别题号的正则：纯数字行
    num_re = re.compile(r'^\d+$')
    # 题型
    type_re = re.compile(r'【(判断题|单选题|多选题)】')
    # 选项字母
    letter_re = re.compile(r'^\s*([A-E])\.?\s*$')
    # 参考答案
    answer_re = re.compile(r'参考答案[：:]\s*([A-Ea-e]+)')

    while i < total:
        line = paragraphs[i]
        norm = _norm(line)

        # ── 章节标题 ──
        if norm.startswith("第") and "章" in norm:
            chapter = norm
            i += 1
            continue

        # ── 题号（纯数字）──
        if num_re.match(norm):
            # 接下来应该跟题型
            q_num = int(norm)
            i += 1
            if i >= total:
                break

            # 找题型
            type_match = type_re.match(_norm(paragraphs[i]))
            if not type_match:
                # 可能不是题目，跳过
                continue

            q_type = type_match.group(1)
            i += 1

            # 题干文本（直到遇到选项字母行）
            question_lines = []
            while i < total:
                norm_line = _norm(paragraphs[i])
                if letter_re.match(_norm(paragraphs[i])):
                    break
                # 停止条件：遇到"正确"/"本题"/"参考答案"
                if norm_line in ("正确", "错误") or norm_line.startswith("本题总得分") or norm_line.startswith("参考答案"):
                    break
                if norm_line:
                    question_lines.append(paragraphs[i])
                i += 1

            question_text = "".join(question_lines).strip()

            # ── 解析选项 ──
            options = []
            while i < total:
                m = letter_re.match(_norm(paragraphs[i]))
                if m:
                    letter = m.group(1)
                    i += 1
                    # 选项内容：可能跨多行，直到下一个字母行或特殊行
                    opt_lines = []
                    while i < total:
                        norm_line = _norm(paragraphs[i])
                        if letter_re.match(_norm(paragraphs[i])):
                            break
                        if norm_line in ("正确", "错误") or norm_line.startswith("本题总得分") or norm_line.startswith("参考答案"):
                            break
                        if norm_line:
                            opt_lines.append(paragraphs[i])
                        i += 1
                    opt_text = "".join(opt_lines).strip()
                    options.append({"letter": letter, "text": opt_text})
                else:
                    # 非选项行，检查是否是答案行
                    ans_match = answer_re.match(_norm(paragraphs[i]))
                    if ans_match:
                        break
                    # 跳过其他行（"正确"、"本题总得分"等）
                    i += 1

            # ── 找参考答案 ──
            answer_letters = []
            while i < total:
                norm_line = _norm(paragraphs[i])
                ans_match = answer_re.match(norm_line)
                if ans_match:
                    raw_ans = ans_match.group(1).upper()
                    answer_letters = list(raw_ans)
                    i += 1
                    break
                # 如果遇到下一个题号或章节，停止
                if num_re.match(norm_line) or (norm_line.startswith("第") and "章" in norm_line):
                    break
                i += 1

            # ── 计算答案对应的选项内容 ──
            answer_texts = []
            opt_map = {o["letter"]: o["text"] for o in options}
            for al in answer_letters:
                if al in opt_map:
                    answer_texts.append(opt_map[al])

            if question_text:
                questions.append({
                    "chapter": chapter,
                    "number": q_num,
                    "type": q_type,
                    "question": question_text,
                    "options": options,
                    "answer": answer_letters,
                    "answer_texts": answer_texts,
                })
            continue

        i += 1

    return questions


# ═════════════════ 生成 JSON 题库 ═════════════════

def build_bank():
    """解析 docx → 生成 answer_bank.json"""
    if not DOCX_PATH.exists():
        log.error("[题库] answer.docx 不存在: %s", DOCX_PATH)
        return False

    log.info("[题库] 正在解析 %s ...", DOCX_PATH)
    questions = parse_answer_docx()
    log.info("[题库] 解析完成，共 %d 道题", len(questions))

    # 按章节统计
    chapters = {}
    for q in questions:
        ch = q["chapter"]
        chapters[ch] = chapters.get(ch, 0) + 1
    for ch, cnt in chapters.items():
        log.info("[题库]   %s: %d 题", ch, cnt)

    with open(BANK_PATH, "w", encoding="utf-8") as f:
        json.dump(questions, f, ensure_ascii=False, indent=2)
    log.info("[题库] 已保存: %s", BANK_PATH)
    return True


# ═════════════════ 加载题库 ═════════════════

_bank_cache = None

def load_bank() -> list[dict]:
    """加载题库（带缓存），如果 JSON 不存在则自动从 docx 生成。"""
    global _bank_cache
    if _bank_cache is not None:
        return _bank_cache

    if not BANK_PATH.exists():
        log.info("[题库] answer_bank.json 不存在，自动生成...")
        if not build_bank():
            return []

    try:
        with open(BANK_PATH, "r", encoding="utf-8") as f:
            _bank_cache = json.load(f)
        log.info("[题库] 已加载 %d 道题", len(_bank_cache))
        return _bank_cache
    except Exception as e:
        log.error("[题库] 加载失败: %s", e)
        return []


# ═════════════════ 查找答案 ═════════════════

def _similarity(a: str, b: str) -> float:
    """简单的文本相似度：基于最长公共子序列比例。"""
    a = _norm(a)
    b = _norm(b)
    if not a or not b:
        return 0.0
    # 去除标点符号干扰
    for ch in "（）()、，,。.；;：:！!？?""''\"' \t\n":
        a = a.replace(ch, "")
        b = b.replace(ch, "")
    if not a or not b:
        return 0.0

    # LCS
    m, n = len(a), len(b)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            if a[i-1] == b[j-1]:
                dp[i][j] = dp[i-1][j-1] + 1
            else:
                dp[i][j] = max(dp[i-1][j], dp[i][j-1])
    lcs = dp[m][n]
    return lcs / max(m, n)


def find_answer(question_text: str, options: list[dict], q_type: str = "") -> list[str] | None:
    """在题库中查找答案。

    参数:
        question_text: 题干文本
        options: 实际测试的选项列表 [{"letter": "A", "text": "..."}, ...]
        q_type: 题型（可选，用于辅助匹配）

    返回:
        答案字母列表（对应实际测试的选项），如 ["A"] 或 ["A", "C", "D"]
        未找到返回 None
    """
    bank = load_bank()
    if not bank:
        log.warning("[题库] 题库为空，无法查找")
        return None

    if not question_text:
        log.warning("[题库] 题干为空，无法查找")
        return None

    q_norm = _norm(question_text)
    # 去除题干中的括号占位符（如 "（     ）"）
    q_clean = re.sub(r'[（(]\s*[）)]', '', q_norm)
    q_clean = re.sub(r'[（(].*?[）)]', '', q_clean)  # 去掉括号内容
    q_clean = re.sub(r'[（）()\s]', '', q_clean)

    # ── 第一轮：高精度匹配（相似度 > 0.6）──
    best_match = None
    best_score = 0.0

    for entry in bank:
        entry_q = _norm(entry["question"])
        entry_q = re.sub(r'[（(].*?[）)]', '', entry_q)
        entry_q = re.sub(r'[（）()\s]', '', entry_q)

        score = _similarity(q_clean, entry_q)
        if score > best_score:
            best_score = score
            best_match = entry

    if best_match is None or best_score < 0.4:
        log.warning("[题库] 未找到匹配题目 (最高相似度: %.2f)", best_score)
        log.debug("[题库] 查找题干: %s", question_text[:80])
        return None

    log.info("[题库] 匹配题目: 相似度 %.2f, %s 第%d题", best_score, best_match["chapter"], best_match["number"])
    log.info("[题库] 题库答案: %s -> %s", "/".join(best_match["answer"]), best_match["answer_texts"])

    # ── 将题库答案内容映射到实际测试选项字母 ──
    # 题库中参考答案的选项内容
    answer_texts = best_match["answer_texts"]
    if not answer_texts:
        # 答案内容为空，尝试直接用字母匹配
        log.warning("[题库] 答案内容为空，尝试直接字母匹配")
        return best_match["answer"]

    # 在实际测试选项中找到内容匹配的选项
    result_letters = []
    for ans_text in answer_texts:
        ans_norm = _norm(ans_text)
        ans_clean = re.sub(r'[（）()\s]', '', ans_norm)

        best_opt_letter = None
        best_opt_score = 0.0
        for opt in options:
            opt_norm = _norm(opt["text"])
            opt_clean = re.sub(r'[（）()\s]', '', opt_norm)
            opt_score = _similarity(ans_clean, opt_clean)
            if opt_score > best_opt_score:
                best_opt_score = opt_score
                best_opt_letter = opt["letter"]

        if best_opt_letter and best_opt_score >= 0.5:
            result_letters.append(best_opt_letter)
            log.info("[题库] 答案「%s」-> 实际选项 %s (相似度 %.2f)", ans_text, best_opt_letter, best_opt_score)
        else:
            log.warning("[题库] 答案「%s」未找到匹配选项 (最高相似度 %.2f)", ans_text, best_opt_score)

    if not result_letters:
        log.warning("[题库] 未能映射到任何实际选项，返回题库原始字母")
        return best_match["answer"]

    return result_letters


# ═════════════════ 命令行入口 ═════════════════

if __name__ == "__main__":
    import sys, io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # 解析 docx → JSON
    build_bank()

    # 测试查找
    bank = load_bank()
    print(f"\n题库共 {len(bank)} 道题")

    # 模拟测试：题干顺序打乱
    test_q = "体育运动是加强生命活动、延缓人体衰老、促进人类进化的有效手段，是影响人体发展的唯一因素。"
    test_opts = [
        {"letter": "A", "text": "错"},
        {"letter": "B", "text": "对"},
    ]
    result = find_answer(test_q, test_opts, "判断题")
    print(f"\n测试: {test_q[:40]}...")
    print(f"选项: {[(o['letter'], o['text']) for o in test_opts]}")
    print(f"答案: {result}")
