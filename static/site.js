const progress = document.querySelector(".reading-progress > div");
if (progress) {
  const measure = () => {
    const total = document.documentElement.scrollHeight - window.innerHeight;
    progress.style.transform = "scaleX(" + (total > 0 ? Math.min(1, window.scrollY / total) : 1) + ")";
  };
  window.addEventListener("scroll", measure, { passive: true });
  window.addEventListener("resize", measure);
  measure();
}
const contents = document.querySelector(".toc details");
if (contents && window.matchMedia("(max-width: 760px)").matches) {
  contents.open = false;
}
