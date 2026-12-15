/* numflow.js · 机械滚轮数字（NumberFlow 式的逐位跳变）
   用法：给现有读数的节点加 class="num"（控制台里到处已经是 .num），本脚本自动接管。
   数字拆成竖直滚动列，值变化时每位独立滚到位 —— 有进有退，像里程表的滚轮；
   位数不变时只改目标位（不重建 DOM），所以训练中的百分比每帧刷新也不会抖。
   无障碍：读屏读节点自身的 aria-label（完整新值），滚动列全部 aria-hidden。 */
(() => {
  if (window.__numflow) return;
  const SEL = ".num";
  const DUR = 420, FAST = 170;
  const state = new WeakMap(); // node -> { raw, cols, junk, fast }

  const isDigit = (c) => c >= "0" && c <= "9";
  const cellY = (d) => "translate3d(0," + (-10 * d) + "%,0)";

  function makeColumn() {
    const wrap = document.createElement("span");
    wrap.className = "nf-c";
    wrap.setAttribute("aria-hidden", "true");
    const strip = document.createElement("span");
    strip.className = "nf-s";
    for (let d = 0; d <= 9; d++) {
      const cell = document.createElement("i");
      cell.textContent = String(d);
      strip.appendChild(cell);
    }
    wrap.appendChild(strip);
    return { wrap, strip, digit: 0 };
  }

  function fixedNode(ch) {
    const s = document.createElement("span");
    s.className = "nf-fix";
    s.setAttribute("aria-hidden", "true");
    s.textContent = ch;
    return s;
  }

  function build(node, text) {
    const st = state.get(node);
    const chars = [...text];
    const prevDigits = st ? st.cols.filter((c) => !c.fixed).map((c) => c.digit) : null;
    // 外部若用 textContent 重设过，DOM 只剩一个文本节点、滚动列已丢；此时必须重建，
    // 不能按“同形”走只改 strip 的更新路径（否则第 1 个 fixed 格会把整串文本改成首字符）。
    const sameShape = st && node.children.length === chars.length && st.cols.length === chars.length && chars.every((ch, i) => (isDigit(ch) ? !st.cols[i].fixed : st.cols[i].fixed));
    if (!sameShape) {
      // 结构变了（位数、符号位置）：整块重建，首次直接落位
      node.textContent = "";
      node.classList.add("nf");
      const cols = [];
      for (const ch of chars) {
        if (isDigit(ch)) { const c = makeColumn(); node.appendChild(c.wrap); cols.push({ ...c, digit: +ch }); }
        else { node.appendChild(fixedNode(ch)); cols.push({ fixed: true }); }
      }
      cols.forEach((c) => { if (!c.fixed) c.strip.style.transform = cellY(c.digit); });
      state.set(node, { raw: text, cols, junk: node.textContent, fast: false });
      node.setAttribute("aria-label", text);
      return;
    }
    // 同形：只滚动变化的那几位
    const st2 = state.get(node);
    const fast = st2.fast;
    let di = 0;
    chars.forEach((ch, i) => {
      const col = st2.cols[i];
      if (col.fixed) {
        // 固定字符也可能变（%、/ 之类），变了就换文本
        if (node.childNodes[i] && node.childNodes[i].textContent !== ch) node.childNodes[i].textContent = ch;
        return;
      }
      const target = +ch;
      if (col.digit === target) { di++; return; }
      const from = col.digit;
      col.strip.style.transition = "none";
      col.strip.style.transform = cellY(from);
      void col.strip.offsetHeight;
      col.strip.style.transition = "transform " + (fast ? FAST : DUR) + "ms cubic-bezier(.22,1,.36,1)";
      col.strip.style.transform = cellY(target);
      col.digit = target;
      di++;
    });
    st2.raw = text;
    st2.junk = node.textContent;
    node.setAttribute("aria-label", text);
  }

  let lastTick = 0;
  function sync(node) {
    const now = performance.now();
    const st = state.get(node);
    if (st) st.fast = now - lastTick < 240;
    lastTick = now;
    build(node, node.textContent.replace(/\s+/g, " ").trim());
  }

  const mo = new MutationObserver((list) => {
    const seen = new Set();
    for (const m of list) {
      const n = m.target.nodeType === 3 ? m.target.parentElement : m.target;
      const el = n && n.closest ? n.closest(SEL) : null;
      if (!el || seen.has(el)) continue;
      seen.add(el);
      const st = state.get(el);
      // 自己的写入不算外部变化（滚动列里全是 0-9 的拼接文本）
      if (st && el.textContent === st.junk) continue;
      sync(el);
    }
  });

  function scan(root) {
    if (!root.querySelectorAll) return;
    root.querySelectorAll(SEL).forEach((n) => {
      if (!state.has(n)) {
        const st0 = { raw: "", cols: [], junk: "", fast: false };
        state.set(n, st0);
        build(n, n.textContent.replace(/\s+/g, " ").trim() || "--");
      }
    });
  }

  function boot() {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return; // 减动效：不接管，保持原样跳变
    scan(document);
    mo.observe(document.body, { subtree: true, childList: true, characterData: true });
    window.__numflow = { rescan: () => scan(document), count: () => document.querySelectorAll(".num.nf").length };
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
