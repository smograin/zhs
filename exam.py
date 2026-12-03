"""智慧树自动播放 - 章节测试处理

智慧树测试页面 DOM 结构（从实际 HTML 提取）:
- .examPaper_subject  每道题容器（一次只显示一道，其余 display:none）
- .subject_stem       题干区
- .subject_num        题号 (1, 2, ...)
- .subject_type > span 题型 (【判断题】【单选题】【多选题】)
- .subject_describe   题目文本（closed Shadow DOM，DOM 无法提取，由 API 提供）
- .subject_node       选项容器
- .nodeLab            单个选项（可点击）
- .label              选项内可点击区域
- span.mr10           选项字母 (A. B. ...)
- span.mr10.ABCase    选项字母（单选/多选题使用此样式）
- .node_detail.examquestions-answer  选项文本
- input[type=radio]   单选/判断题
- input[type=checkbox] 多选题
- .switch-btn-box     上一题/下一题导航
- button 提交作业 / 暂存作业
- .answerCard         答题卡侧栏

重要：点击测试入口后，智慧树会在**新标签页**打开测试页面，
所以 enter_test() 必须捕获新 page，后续所有操作在新 page 上执行。
"""
import logging, time, re

log = logging.getLogger("zhihuishu")


# ═══════════════ HTML 清理 ═══════════════

def _strip_html(text: str) -> str:
    """去除 HTML 标签和实体，返回纯文本"""
    if not text:
        return ""
    clean = re.sub(r'<[^>]+>', '', text)
    clean = clean.replace('&nbsp;', ' ').replace('&amp;', '&')
    clean = clean.replace('&lt;', '<').replace('&gt;', '>')
    clean = clean.replace('&ensp;', ' ').replace('&emsp;', ' ')
    return clean.strip()


# ═══════════════ API 拦截获取题干 ═══════════════

def _capture_api_questions(page, timeout_ms: int = 15000) -> list[dict] | None:
    """拦截 doHomework API 响应，提取题目数据。

    智慧树测试页面的 Vue 富文本组件可能因 JS 错误渲染失败，
    导致 DOM 中 .subject_describe 题干为空。
    但 doHomework API 响应包含完整的题目数据。

    此函数设置响应监听器后重新加载页面，捕获 API 响应。

    返回题目列表，每题:
    {
        "type": "判断题" | "单选题" | "多选题",
        "question": "题干纯文本（已去 HTML）",
        "options": [{"id": 123, "content": "选项内容"}],
    }
    失败返回 None。
    """
    captured = {"questions": None}

    def on_response(response):
        try:
            if 'doHomework' in response.url and response.status == 200:
                json_data = response.json()
                exam_base = json_data.get("rt", {}).get("examBase", {})
                parts = exam_base.get("workExamParts", [])
                questions = []
                for part in parts:
                    for q in part.get("questionDtos", []):
                        q_type = q.get("questionType", {}).get("name", "")
                        q_text = _strip_html(q.get("name", ""))
                        opts = []
                        for o in q.get("questionOptions", []):
                            opts.append({
                                "id": o.get("id"),
                                "content": _strip_html(o.get("content", "")),
                            })
                        questions.append({
                            "type": q_type,
                            "question": q_text,
                            "options": opts,
                        })
                if questions:
                    captured["questions"] = questions
        except Exception:
            pass

    page.on("response", on_response)

    try:
        page.reload(wait_until="domcontentloaded", timeout=timeout_ms)
        page.wait_for_timeout(4000)
    except Exception as e:
        log.debug("[测试] API 拦截 reload 异常: %s", e)

    page.remove_listener("response", on_response)

    result = captured["questions"]
    if result:
        log.info("[测试] API 拦截成功，获取 %d 道题", len(result))
        for i, q in enumerate(result):
            log.info(
                "[测试] API 题目 %d: [%s] %s (选项: %s)",
                i + 1, q["type"], q["question"][:50],
                ", ".join(f"{o['content'][:15]}" for o in q["options"]),
            )
        return result

    log.warning("[测试] API 拦截未捕获到题目数据")
    return None


# ═══════════════ 测试入口检测 ═══════════════

def find_test_entry(page):
    """在侧边栏找到当前播放视频之后的下一个章节测试入口（.test-box）。

    智慧树侧边栏中视频和测试按顺序排列，当前播放的视频带有 active/current 标记。
    此函数找到当前 active 视频之后的第一个 .test-box，而非侧边栏中第一个测试。
    """
    try:
        test_boxes = page.locator(".test-box")
        count = test_boxes.count()
        if count == 0:
            return None

        # 用 JS 找到当前 active 视频之后的第一个 .test-box 索引
        idx = page.evaluate("""() => {
            const testBoxes = Array.from(document.querySelectorAll('.test-box'));
            if (testBoxes.length === 0) return -1;

            // 找到当前播放/激活的视频项
            const activeSelectors = [
                '.section.active',
                '[class*="section"][class*="active"]',
                '[class*="current"]',
                'li.active',
                '.active',
            ];
            let activeEl = null;
            for (const sel of activeSelectors) {
                activeEl = document.querySelector(sel);
                if (activeEl) break;
            }

            // 没有激活项 → 回退到第一个
            if (!activeEl) return 0;

            // 找到 active 元素之后的第一个 .test-box（DOM 顺序）
            for (let i = 0; i < testBoxes.length; i++) {
                if (activeEl.compareDocumentPosition(testBoxes[i]) & Node.DOCUMENT_POSITION_FOLLOWING) {
                    return i;
                }
            }

            // active 之后没有测试 → 回退到第一个
            return 0;
        }""")

        if idx is not None and idx >= 0 and idx < count:
            box = test_boxes.nth(idx)
            try:
                if box.is_visible():
                    return box
            except Exception:
                pass

        # 兜底：第一个可见的 .test-box
        for i in range(count):
            box = test_boxes.nth(i)
            try:
                if box.is_visible():
                    return box
            except Exception:
                continue
    except Exception:
        pass
    return None


def find_mastery_exam_entry(page):
    """找到"去答题"按钮（mastery-btn-free-exam），返回 locator 或 None"""
    try:
        btn = page.locator(".mastery-btn-free-exam")
        for i in range(btn.count()):
            el = btn.nth(i)
            try:
                if el.is_visible():
                    return el
            except Exception:
                continue
    except Exception:
        pass
    return None


def detect_chapter_test(page) -> bool:
    """检测当前页面是否有可进入的章节测试"""
    entry = find_test_entry(page) or find_mastery_exam_entry(page)
    return entry is not None


def enter_test(page, context) -> "Page | None":
    """点击章节测试入口，等待新标签页打开，返回新 page 对象。

    智慧树点击测试入口后会新开标签页打开测试页面，
    所以需要用 context.expect_event('page') 捕获新 page。

    返回新标签页的 Page 对象，失败返回 None。
    """
    # 先找到入口
    entry = find_test_entry(page) or find_mastery_exam_entry(page)
    if not entry:
        log.warning("[测试] 未找到测试入口")
        return None

    # 点击入口，同时监听新标签页打开
    try:
        with context.expect_event('page') as new_page_info:
            entry.click()
        new_page = new_page_info.value
        log.info("[测试] 已点击测试入口，新标签页已打开: %s", new_page.url)
        # 等待新页面加载
        new_page.wait_for_load_state("domcontentloaded", timeout=15000)
        new_page.wait_for_timeout(2000)
        return new_page
    except Exception as e:
        log.warning("[测试] 点击测试入口后未捕获到新标签页: %s", e)

    # 兜底：检查 context 中是否多出了新 page
    try:
        all_pages = context.pages
        for p in all_pages:
            if p != page and is_exam_page(p):
                log.info("[测试] 在 context 中找到测试页面: %s", p.url)
                p.wait_for_load_state("domcontentloaded", timeout=10000)
                return p
    except Exception as e:
        log.debug("[测试] 兜底查找新 page 失败: %s", e)

    return None


# ═══════════════ 测试页面检测 ═══════════════

def is_exam_page(page) -> bool:
    """判断当前是否已进入测试/考试页面"""
    try:
        # 检查测试页面特征选择器
        exam_selectors = [
            ".examPaper_subject",
            ".examPaper_box",
            ".subject_type",
            ".subject_node",
        ]
        for sel in exam_selectors:
            if page.locator(sel).count() > 0:
                return True

        # URL 特征
        url = page.url
        if any(kw in url for kw in ("exam", "test", "ExamDo", "examDo", "doExam", "stuExamWeb")):
            return True
    except Exception:
        pass
    return False


# ═══════════════ 单题解析 ═══════════════

def _parse_one_question(subject_el) -> dict | None:
    """解析单个 .examPaper_subject 元素，返回题目字典。

    返回:
    {
        "type": "判断题" | "单选题" | "多选题",
        "question": "题目文本",
        "options": [{"letter": "A", "text": "选项文本"}, ...],
    }
    """
    try:
        # ── 提取题型 ──
        type_el = subject_el.locator(".subject_type")
        type_text = type_el.first.inner_text().strip() if type_el.count() > 0 else ""
        quiz_type = "单选题"
        if "判断题" in type_text:
            quiz_type = "判断题"
        elif "多选题" in type_text:
            quiz_type = "多选题"
        elif "单选题" in type_text:
            quiz_type = "单选题"


        # ── 提取选项 ──
        options = []
        node_container = subject_el.locator(".subject_node")
        if node_container.count() > 0:
            node_els = node_container.first.locator(".nodeLab")
            for i in range(node_els.count()):
                node = node_els.nth(i)
                try:
                    # 提取字母: span.mr10 或 span.mr10.ABCase
                    letter_el = node.locator("span.mr10")
                    letter = ""
                    if letter_el.count() > 0:
                        letter_text = letter_el.first.inner_text().strip()
                        # 提取单个字母 (A., B., ...) -> A, B
                        m = re.match(r'([A-Za-z])\.?', letter_text)
                        if m:
                            letter = m.group(1).upper()

                    # 提取选项文本
                    detail_el = node.locator(".node_detail")
                    opt_text = ""
                    if detail_el.count() > 0:
                        opt_text = detail_el.first.inner_text().strip()

                    if letter:
                        options.append({"letter": letter, "text": opt_text})
                except Exception as e:
                    log.debug("[测试] 解析选项 %d 异常: %s", i, e)
                    continue

        if not options:
            return None

        return {
            "type": quiz_type,
            "question": "",  # 题干由 API 提供
            "options": options,
        }

    except Exception as e:
        log.warning("[测试] 解析题目异常: %s", e)
        return None


# ═══════════════ 全部题目解析 ═══════════════

def parse_exam_questions(page, api_questions: list[dict] | None = None) -> list[dict]:
    """解析测试页面所有题目（包括隐藏的），返回题目列表。

    智慧树测试页面一次只显示一道题，其余 display:none，
    但 DOM 中所有题目都存在，可直接遍历 .examPaper_subject。

    参数:
        api_questions: 从 doHomework API 拦截的题目数据。
            如果提供，用 API 的题干文本补充 DOM 中为空的题干。
            （Vue 富文本组件渲染失败时 .subject_describe 为空）
    """
    questions = []
    try:
        subjects = page.locator(".examPaper_subject")
        count = subjects.count()
        log.info("[测试] 找到 %d 个题目容器 (.examPaper_subject)", count)

        for i in range(count):
            subject = subjects.nth(i)
            q = _parse_one_question(subject)
            if q:
                q["index"] = i  # 记录在 DOM 中的位置

                # ── 如果 DOM 题干为空，用 API 数据补充 ──
                if not q["question"] and api_questions and i < len(api_questions):
                    api_q = api_questions[i]
                    q["question"] = api_q.get("question", "")
                    # 如果 API 题型更准确也更新
                    if api_q.get("type"):
                        q["type"] = api_q["type"]
                    log.info("[测试] 题目 %d 题干从 API 补充", i + 1)

                questions.append(q)
                log.info(
                    "[测试] 题目 %d: [%s] %s (选项: %s)",
                    i + 1, q["type"], q["question"][:40],
                    ", ".join(f"{o['letter']}. {o['text'][:15]}" for o in q["options"]),
                )
            else:
                log.warning("[测试] 题目 %d 解析失败", i + 1)

    except Exception as e:
        log.error("[测试] 解析题目异常: %s", e)

    return questions


# ═══════════════ 可见题目定位 ═══════════════

def _get_visible_subject(page):
    """获取当前可见的题目容器（非 display:none 的 .examPaper_subject）。"""
    try:
        # 用 JS 找到可见的题目容器索引
        idx = page.evaluate("""() => {
            const subjects = document.querySelectorAll('.examPaper_subject');
            for (let i = 0; i < subjects.length; i++) {
                const el = subjects[i];
                // 检查元素及所有祖先都不是 display:none
                let node = el;
                let visible = true;
                while (node) {
                    const style = window.getComputedStyle(node);
                    if (style.display === 'none') { visible = false; break; }
                    node = node.parentElement;
                }
                if (visible) return i;
            }
            return 0;
        }""")
        return page.locator(".examPaper_subject").nth(idx)
    except Exception:
        return page.locator(".examPaper_subject").first


# ═══════════════ 答案选择 ═══════════════

def _select_answer(page, subject_el, answer_letters: list[str], quiz_type: str) -> bool:
    """在指定题目容器中选择答案选项。

    answer_letters: 答案字母列表，如 ["A"] 或 ["A", "C", "D"]
    """
    try:
        node_container = subject_el.locator(".subject_node")
        if node_container.count() == 0:
            log.warning("[测试] 未找到选项容器 .subject_node")
            return False

        node_els = node_container.first.locator(".nodeLab")
        selected = []

        for i in range(node_els.count()):
            node = node_els.nth(i)
            try:
                # 获取选项字母
                letter_el = node.locator("span.mr10")
                if letter_el.count() == 0:
                    continue
                letter_text = letter_el.first.inner_text().strip()
                m = re.match(r'([A-Za-z])\.?', letter_text)
                if not m:
                    continue
                letter = m.group(1).upper()

                if letter in answer_letters:
                    # 点击 .label（选项的可点击区域）
                    label = node.locator(".label")
                    if label.count() > 0:
                        label.first.click()
                    else:
                        node.click()
                    selected.append(letter)
                    log.info("[测试] 已选择选项 %s", letter)
                    page.wait_for_timeout(300)

            except Exception as e:
                log.debug("[测试] 点击选项 %d 异常: %s", i, e)

        if selected:
            log.info("[测试] 已选择: %s", "/".join(selected))
            return True
        else:
            log.warning("[测试] 未成功选择任何选项")
            return False

    except Exception as e:
        log.error("[测试] 选择答案异常: %s", e)
        return False


# ═══════════════ DeepSeek 答题 ═══════════════

def _get_answer_from_bank(quiz: dict, available_letters: list) -> list[str] | None:
    """从本地题库查找答案。

    实际测试的选项顺序是随机的，所以通过题干内容匹配题库原题，
    再用题库答案的选项内容去匹配实际测试的选项字母。

    找到 → 返回答案字母列表（如 ["A"] 或 ["A", "C", "D"]）。
    未找到 → 返回 None，调用方应跳过该题不填，并停止后续答题。
    """
    from answer_bank import find_answer

    result = find_answer(
        quiz.get("question", ""),
        quiz.get("options", []),
        quiz.get("type", ""),
    )
    if result:
        log.info("[测试] 题库返回答案: %s", "/".join(result))
        return result

    # 题库未命中 → 🔴 终止程序，让用户手动处理
    log.error(
        "❌ 题库未找到答案，停止答题！\n"
        "    题目: %s\n"
        "    选项: %s\n"
        "    请手动作答后重新运行脚本。",
        quiz.get("question", "")[:100],
        [(o["letter"], o["text"][:20]) for o in quiz.get("options", [])],
    )
    return None


# ═══════════════ 答题卡导航 ═══════════════

def _click_answer_card_item(page, question_num: int) -> bool:
    """点击答题卡中的第 N 题以跳转到该题。question_num 从 1 开始。"""
    try:
        items = page.locator(".answerCard_list1 li")
        if items.count() >= question_num:
            items.nth(question_num - 1).click()
            log.info("[测试] 已点击答题卡第 %d 题", question_num)
            page.wait_for_timeout(500)
            return True
    except Exception as e:
        log.debug("[测试] 点击答题卡失败: %s", e)
    return False


def _click_next_question(page) -> bool:
    """点击"下一题"按钮"""
    try:
        btn = page.locator("button:has-text('下一题')")
        for i in range(btn.count()):
            el = btn.nth(i)
            try:
                if el.is_visible() and not el.is_disabled():
                    el.click()
                    log.info("[测试] 已点击 [下一题]")
                    page.wait_for_timeout(800)
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


# ═══════════════ 提交 ═══════════════

def _submit_exam(page) -> bool:
    """点击提交作业按钮"""
    try:
        btn = page.locator("button:has-text('提交作业')")
        for i in range(btn.count()):
            el = btn.nth(i)
            try:
                if el.is_visible():
                    el.click()
                    log.info("[测试] 已点击 [提交作业]")
                    page.wait_for_timeout(1000)
                    _handle_confirm_dialog(page)
                    return True
            except Exception:
                continue
    except Exception:
        pass

    # 兜底选择器
    for sel in [".btnStyleXSumit", "button:has-text('提交')"]:
        try:
            btn = page.locator(sel)
            for i in range(btn.count()):
                el = btn.nth(i)
                try:
                    if el.is_visible():
                        el.click()
                        log.info("[测试] 已点击提交按钮 (selector: %s)", sel)
                        page.wait_for_timeout(1000)
                        _handle_confirm_dialog(page)
                        return True
                except Exception:
                    continue
        except Exception:
            continue

    log.warning("[测试] 未找到提交按钮")
    return False


def _handle_confirm_dialog(page):
    """处理提交后可能弹出的确认弹窗"""
    for sel in [
        "button:has-text('确定')",
        "button:has-text('确认')",
        "button:has-text('是的')",
        ".el-message-box__btns button:last-child",
        ".el-dialog__footer button:has-text('确')",
    ]:
        try:
            btn = page.locator(sel)
            if btn.count() > 0:
                for i in range(btn.count()):
                    try:
                        el = btn.nth(i)
                        if el.is_visible():
                            el.click(timeout=2000)
                            log.info("[测试] 已点击确认弹窗")
                            page.wait_for_timeout(1000)
                            return
                    except Exception:
                        continue
        except Exception:
            continue


# ═══════════════ 逐题作答 ═══════════════

def answer_exam_questions(
    page,
    questions: list[dict],
    default_answer: str = "A",
) -> int:
    """
    逐题作答：使用答题卡导航到每道题，解析当前题，选择答案。

    注意：page 是**测试标签页**（新打开的），不是视频页。

    返回成功作答的题目数。
    """
    answered = 0
    total = len(questions)

    for q_idx, q in enumerate(questions):
        question_num = q_idx + 1

        log.info(
            "[测试] ── 第 %d/%d 题 [%s] ──",
            question_num, total, q["type"],
        )

        # ── 通过答题卡跳转到该题 ──
        if question_num > 1:
            _click_answer_card_item(page, question_num)
            page.wait_for_timeout(500)

        # ── 重新解析当前可见题目（获取最新的选项字母）──
        # 题干来自 API，DOM 仅提供选项字母
        original_question = q.get("question", "")
        original_type = q.get("type", "")
        try:
            visible_subject = _get_visible_subject(page)
            current_q = _parse_one_question(visible_subject)
            if current_q:
                # 用 DOM 刷新选项（字母可能因导航变化）
                q = current_q
                q["index"] = q_idx
                # 如果 DOM 题干为空，恢复原始题干（来自 API）
                if not q.get("question"):
                    q["question"] = original_question
                if not q.get("type"):
                    q["type"] = original_type
        except Exception:
            pass

        # ── 获取答案 ──
        available_letters = [o["letter"] for o in q.get("options", [])]
        if not available_letters:
            log.warning("[测试] 第 %d 题无选项，跳过", question_num)
            _click_next_question(page)
            continue

        answer_letters = _get_answer_from_bank(q, available_letters)

        # ── 题库未命中 → 不填答案，停止答题（log.error 已触发终止）──
        if answer_letters is None:
            log.warning("[测试] 第 %d 题未填答案，停止后续答题", question_num)
            return answered

        # ── 选择答案 ──
        try:
            visible_subject = _get_visible_subject(page)
            ok = _select_answer(page, visible_subject, answer_letters, q["type"])
            if ok:
                answered += 1
        except Exception as e:
            log.warning("[测试] 选择答案异常: %s", e)

        # ── 点击下一题保存 ──
        if question_num < total:
            _click_next_question(page)

    return answered


# ═══════════════ 完整测试流程 ═══════════════

def handle_chapter_test(page, context, default_answer: str = "A", auto_answer: bool = True) -> bool:
    """处理章节测试的完整流程：

    1. 在视频页(page)上点击测试入口
    2. 捕获新打开的测试标签页(exam_page)
    3. 在 exam_page 上解析题目、作答、提交
    4. 关闭 exam_page，回到视频页

    参数:
        page:     视频页面（智慧树主页面）
        context:  浏览器 context（用于捕获新标签页）
        default_answer: 默认答案（题库未命中时兜底）
        auto_answer: 是否自动作答

    返回 True 表示成功处理了测试。
    """
    log.info("[测试] 检测到章节测试入口...")

    exam_page = None

    # ── 1. 点击入口，捕获新标签页 ──
    exam_page = enter_test(page, context)
    if exam_page is None:
        log.warning("[测试] 无法进入测试页面（未捕获到新标签页）")
        return False

    log.info("[测试] 已在新标签页打开测试: %s", exam_page.url)

    # 等待测试页面加载
    for _ in range(5):
        if is_exam_page(exam_page):
            break
        exam_page.wait_for_timeout(2000)
    else:
        log.info("[测试] 未检测到标准测试页面标记，尝试直接解析题目...")

    # ── 1.5 拦截 doHomework API 获取题干（DOM 题干可能渲染失败）──
    api_questions = _capture_api_questions(exam_page)

    # ── 2. 在测试页面上解析所有题目（合并 API 题干 + DOM 选项）──
    questions = parse_exam_questions(exam_page, api_questions=api_questions)
    if not questions:
        log.warning("[测试] 未找到任何题目，关闭测试标签页")
        try:
            exam_page.close()
        except Exception:
            pass
        return False

    log.info("[测试] 共 %d 道题，开始作答...", len(questions))

    # ── 3. 作答 ──
    if not auto_answer:
        log.info("[测试] 自动答题已关闭，等待手动完成...")
        input("[测试] 完成后按回车继续...")
        try:
            exam_page.close()
        except Exception:
            pass
        return True

    answered = answer_exam_questions(
        exam_page, questions,
        default_answer=default_answer,
    )
    log.info("[测试] 已作答 %d/%d 题", answered, len(questions))

    # ── 4. 提交 ──
    exam_page.wait_for_timeout(1000)
    if _submit_exam(exam_page):
        log.info("[测试] 测试已提交")
    else:
        log.warning("[测试] 提交失败，可能需要手动提交")

    # ── 5. 等待结果页面，关闭测试标签页 ──
    exam_page.wait_for_timeout(3000)

    try:
        exam_page.close()
        log.info("[测试] 已关闭测试标签页，回到视频页面")
    except Exception as e:
        log.warning("[测试] 关闭测试标签页失败: %s", e)

    return True
