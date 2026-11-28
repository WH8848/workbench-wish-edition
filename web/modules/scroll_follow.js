import { $ } from "./state.js";
import { prefersReducedMotion } from "./utils.js";

// ---- 智能跟底滚动控制器（仿 DeepSeek Harness ScrollFollow） ----

export const scrollFollow = (() => {
  let following = true;
  let programmaticUntil = 0;
  let bound = false;
  let btnHideTimer = null;

  const getScroller = () => $("#messages-scroll");
  const getBtn = () => $("#scroll-bottom-btn");

  const distFromBottom = (el) => {
    if (!el) return 0;
    return Math.max(0, el.scrollHeight - el.scrollTop - el.clientHeight);
  };

  const syncUi = (el) => {
    if (!el) return;
    el.classList.toggle("is-following-tail", following);
    const btn = getBtn();
    if (!btn) return;
    const dist = distFromBottom(el);
    const shouldShow = !following && dist > 150 && !$("#detail-view")?.hidden;
    if (shouldShow) {
      clearTimeout(btnHideTimer);
      btn.hidden = false;
      requestAnimationFrame(() => btn.classList.add("is-visible"));
    } else if (!btn.hidden) {
      btn.classList.remove("is-visible");
      clearTimeout(btnHideTimer);
      btnHideTimer = setTimeout(() => {
        if (!btn.classList.contains("is-visible")) btn.hidden = true;
      }, 180);
    }
  };

  const setFollowing = (val) => {
    following = Boolean(val);
    syncUi(getScroller());
  };

  const follow = (force = false, smooth = false) => {
    const el = getScroller();
    if (!el) return;
    if (!force && !following) {
      syncUi(el);
      return;
    }
    following = true;
    const target = Math.max(0, el.scrollHeight - el.clientHeight);
    if (smooth && !prefersReducedMotion() && Math.abs(target - el.scrollTop) > 40) {
      programmaticUntil = Date.now() + 450;
      el.scrollTo({ top: target, behavior: "smooth" });
    } else {
      programmaticUntil = Date.now() + 80;
      el.scrollTop = target;
    }
    syncUi(el);
  };

  const init = () => {
    if (bound) return;
    const el = getScroller();
    if (!el) return;
    bound = true;

    el.addEventListener("wheel", (e) => {
      if (e.deltaY < 0) {
        programmaticUntil = 0;
        if (following) setFollowing(false);
      }
    }, { passive: true });

    el.addEventListener("touchstart", () => {
      programmaticUntil = 0;
    }, { passive: true });

    el.addEventListener("pointerdown", (e) => {
      // 点击滚动条轨道/滑块立即释放自动跟底，绝不与拖拽抢夺
      if (e.offsetX >= el.clientWidth - 14) {
        programmaticUntil = 0;
        if (following) setFollowing(false);
      }
    }, { passive: true });

    el.addEventListener("scroll", () => {
      const dist = distFromBottom(el);
      if (dist <= 36) {
        if (!following) setFollowing(true);
        else syncUi(el);
        return;
      }
      if (Date.now() > programmaticUntil && dist > 90) {
        if (following) setFollowing(false);
        else syncUi(el);
      } else {
        syncUi(el);
      }
    }, { passive: true });

    getBtn()?.addEventListener("click", () => {
      follow(true, true);
    });
  };

  return {
    init,
    follow,
    setFollowing,
    isFollowing: () => following,
    reset: () => { following = true; programmaticUntil = 0; syncUi(getScroller()); },
    hideButton: () => {
      const btn = getBtn();
      if (btn) { btn.classList.remove("is-visible"); btn.hidden = true; }
    },
  };
})();
