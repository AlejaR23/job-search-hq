"use strict";

(function () {
  var prefersReducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function triggerTextEnter(el) {
    if (!el || prefersReducedMotion) return;
    el.classList.remove("is-entering");
    void el.offsetWidth;
    el.classList.add("is-entering");
  }

  /* ========================================================================
     Scroll-Driven Reveal Fallback (when CSS animation-timeline: view() absent)
     ======================================================================== */
  var supportsViewTimeline = typeof CSS !== "undefined" && CSS.supports && CSS.supports("animation-timeline", "view()");
  var revealNodes = document.querySelectorAll("[data-reveal]");

  if (!prefersReducedMotion && !supportsViewTimeline && revealNodes.length) {
    document.documentElement.classList.add("has-reveal");
    if ("IntersectionObserver" in window) {
      var revealObserver = new IntersectionObserver(
        function (entries) {
          entries.forEach(function (entry) {
            if (entry.isIntersecting) {
              entry.target.classList.add("is-visible");
              revealObserver.unobserve(entry.target);
            }
          });
        },
        { threshold: 0.12, rootMargin: "0px 0px -40px 0px" }
      );
      revealNodes.forEach(function (node) {
        revealObserver.observe(node);
      });
    } else {
      revealNodes.forEach(function (node) {
        node.classList.add("is-visible");
      });
    }
  }

  /* ========================================================================
     Liquid-glass Navbar scroll state
     ======================================================================== */
  var navbar = document.querySelector(".navbar");
  function syncNavScroll() {
    if (!navbar) return;
    navbar.classList.toggle("is-scrolled", window.scrollY > 12);
  }
  syncNavScroll();
  window.addEventListener("scroll", syncNavScroll, { passive: true });

  /* ========================================================================
     Theme Toggle (also swaps Hero real screenshot between Light and Dark)
     ======================================================================== */
  var themeToggle = document.getElementById("themeToggle");
  var heroShotImg = document.getElementById("heroShotImg");

  function syncTheme() {
    var isDark = document.documentElement.dataset.theme === "dark";
    if (themeToggle) {
      themeToggle.setAttribute("aria-label", isDark ? "Switch to light theme" : "Switch to dark theme");
    }
    if (heroShotImg) {
      heroShotImg.src = isDark ? "assets/hq-overview-dark.png" : "assets/hq-overview-light.png";
    }
  }
  syncTheme();

  if (themeToggle) {
    themeToggle.addEventListener("click", function () {
      var next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try {
        localStorage.setItem("careerHqLandingTheme", next);
      } catch (e) {}
      syncTheme();
    });
  }

  /* ========================================================================
     Mobile Menu
     ======================================================================== */
  var mobileMenuBtn = document.getElementById("mobileMenuBtn");
  var mobileNav = document.getElementById("mobileNav");
  if (mobileMenuBtn && mobileNav) {
    mobileMenuBtn.addEventListener("click", function () {
      var expanded = mobileMenuBtn.getAttribute("aria-expanded") === "true";
      mobileMenuBtn.setAttribute("aria-expanded", String(!expanded));
      mobileNav.hidden = expanded;
    });
    mobileNav.querySelectorAll("a").forEach(function (link) {
      link.addEventListener("click", function () {
        mobileMenuBtn.setAttribute("aria-expanded", "false");
        mobileNav.hidden = true;
      });
    });
  }

  /* ========================================================================
     Dark Showcase Carousel (Overview -> Board -> List -> Search, slide-in track)
     ======================================================================== */
  var SHOWCASE_SLIDES = [
    {
      title: "Overview",
      desc: "Get a quick read on your search: application progress, promising roles, and items that need attention."
    },
    {
      title: "Board",
      desc: "Move roles across Tracked, Review, Apply, Applied, Interview, and Offer with drag-and-drop or keyboard moves."
    },
    {
      title: "List",
      desc: "Filter To do, In progress, Skipped, and Closed roles sorted by highest Fit score and stars."
    },
    {
      title: "Search",
      desc: "Search configured public company boards by role keyword and location—leads only enter your tracker when you approve them."
    }
  ];

  var showcaseIndex = 0;
  var showcaseTimer = null;
  var showcasePaused = false;
  var showcaseTitle = document.getElementById("showcaseSlideTitle");
  var showcaseDesc = document.getElementById("showcaseSlideDesc");
  var showcaseCopy = document.getElementById("showcaseCopy");
  var showcaseTrack = document.getElementById("showcaseTrack");
  var showcaseFrame = document.getElementById("showcaseFrame");
  var showcaseContainer = document.getElementById("showcaseCarousel");
  var showcaseDots = document.querySelectorAll("#showcaseDots button");

  function renderShowcase(idx, animateText) {
    showcaseIndex = (idx + SHOWCASE_SLIDES.length) % SHOWCASE_SLIDES.length;
    var slide = SHOWCASE_SLIDES[showcaseIndex];
    if (showcaseTitle) showcaseTitle.textContent = slide.title;
    if (showcaseDesc) showcaseDesc.textContent = slide.desc;
    if (animateText) triggerTextEnter(showcaseCopy);
    if (showcaseTrack) {
      showcaseTrack.style.transform = "translate3d(-" + (showcaseIndex * 100) + "%, 0, 0)";
    }
    showcaseDots.forEach(function (dot, i) {
      dot.setAttribute("aria-selected", i === showcaseIndex ? "true" : "false");
    });
  }

  function startShowcaseAuto() {
    if (prefersReducedMotion) return;
    clearInterval(showcaseTimer);
    showcaseTimer = setInterval(function () {
      if (!showcasePaused && !document.hidden) {
        renderShowcase(showcaseIndex + 1, true);
      }
    }, 4800);
  }

  showcaseDots.forEach(function (dot) {
    dot.addEventListener("click", function () {
      renderShowcase(Number(dot.getAttribute("data-slide")), true);
      startShowcaseAuto();
    });
  });

  if (showcaseContainer) {
    showcaseContainer.addEventListener("mouseenter", function () { showcasePaused = true; });
    showcaseContainer.addEventListener("mouseleave", function () { showcasePaused = false; });
    showcaseContainer.addEventListener("focusin", function () { showcasePaused = true; });
    showcaseContainer.addEventListener("focusout", function () { showcasePaused = false; });
  }

  if (showcaseFrame) {
    showcaseFrame.addEventListener("keydown", function (e) {
      if (e.key === "ArrowLeft") {
        renderShowcase(showcaseIndex - 1, true);
        startShowcaseAuto();
      }
      if (e.key === "ArrowRight") {
        renderShowcase(showcaseIndex + 1, true);
        startShowcaseAuto();
      }
    });
  }

  renderShowcase(0, false);
  startShowcaseAuto();

  /* ========================================================================
     Core Features Dual Carousels (Synchronized auto-advance + slide-in track)
     ======================================================================== */
  var LEFT_FEATURES = [
    {
      title: "Progress at a glance",
      caption: "See how many roles are being tracked, reviewed, applied to, or moving through interviews—all in one place."
    },
    {
      title: "Charts that show your momentum",
      caption: "Follow your application progress and see how opportunities are distributed across your pipeline."
    },
    {
      title: "Opportunity cards with the details that matter",
      caption: "Scan each role’s company, title, location, fit score, status, and next step without opening every posting."
    }
  ];

  var RIGHT_FEATURES = [
    {
      title: "A Kanban board built for your pipeline",
      caption: "Move roles across stages and see where each opportunity stands, from first review to offer or outcome."
    },
    {
      title: "A clear stepper for every role",
      caption: "Track each opportunity through key milestones. Update its status as you move from review to application, interview, and beyond."
    },
    {
      title: "Fit scores with a useful next step",
      caption: "See a score from 1 to 5 alongside a plain-language recommendation. Open the role to review the reasons and supporting evidence."
    }
  ];

  var cardState = { left: 0, right: 0 };
  var featuresPaused = false;
  var featuresSyncTimer = null;

  function renderFeatureCard(side, index, animateText) {
    var list = side === "left" ? LEFT_FEATURES : RIGHT_FEATURES;
    var next = (index + list.length) % list.length;
    cardState[side] = next;

    var track = document.getElementById(side === "left" ? "leftFeatureTrack" : "rightFeatureTrack");
    var copy = document.getElementById(side === "left" ? "featureCopyLeft" : "featureCopyRight");
    var title = document.getElementById(side === "left" ? "featureTitleLeft" : "featureTitleRight");
    var caption = document.getElementById(side === "left" ? "featureCaptionLeft" : "featureCaptionRight");
    var dots = document.querySelectorAll("#" + (side === "left" ? "leftCardDots" : "rightCardDots") + " button");

    if (track) {
      track.style.transform = "translate3d(-" + (next * 100) + "%, 0, 0)";
    }
    if (title) title.textContent = list[next].title;
    if (caption) caption.textContent = list[next].caption;
    if (animateText) triggerTextEnter(copy);

    dots.forEach(function (dot, i) {
      dot.setAttribute("aria-selected", i === next ? "true" : "false");
    });
  }

  function startFeaturesSyncAuto() {
    if (prefersReducedMotion) return;
    clearInterval(featuresSyncTimer);
    featuresSyncTimer = setInterval(function () {
      if (!featuresPaused && !document.hidden) {
        renderFeatureCard("left", cardState.left + 1, true);
        renderFeatureCard("right", cardState.right + 1, true);
      }
    }, 5200);
  }

  document.querySelectorAll("[data-card]").forEach(function (dot) {
    dot.addEventListener("click", function () {
      var side = dot.getAttribute("data-card");
      renderFeatureCard(side, Number(dot.getAttribute("data-slide")), true);
      startFeaturesSyncAuto();
    });
  });

  var featuresGrid = document.getElementById("featuresGrid");
  if (featuresGrid) {
    featuresGrid.addEventListener("mouseenter", function () { featuresPaused = true; });
    featuresGrid.addEventListener("mouseleave", function () { featuresPaused = false; });
    featuresGrid.addEventListener("focusin", function () { featuresPaused = true; });
    featuresGrid.addEventListener("focusout", function () { featuresPaused = false; });
  }

  renderFeatureCard("left", 0, false);
  renderFeatureCard("right", 0, false);
  startFeaturesSyncAuto();

  // Footer capability jump links select the exact card slide on click
  document.querySelectorAll("[data-jump-card]").forEach(function (link) {
    link.addEventListener("click", function () {
      var side = link.getAttribute("data-jump-card");
      var slide = Number(link.getAttribute("data-jump-slide"));
      renderFeatureCard(side, slide, true);
      startFeaturesSyncAuto();
    });
  });

  /* ========================================================================
     Dialogs (Download & Real Screen Tour)
     ======================================================================== */
  var downloadDialog = document.getElementById("downloadDialog");
  var demoDialog = document.getElementById("demoDialog");
  var openDownloadBtn = document.getElementById("openDownloadBtn");
  var footerDownloadBtn = document.getElementById("footerDownloadBtn");
  var openDemoBtn = document.getElementById("openDemoBtn");
  var footerDemoBtn = document.getElementById("footerDemoBtn");
  var jumpOverviewBtn = document.getElementById("jumpOverviewBtn");
  var copyStatus = document.getElementById("copyStatus");

  var DEMO_SCREENS = [
    {
      src: "assets/hq-overview-light.png",
      alt: "Job Search HQ Overview screen",
      caption: "Overview gives you stage counts, a Sankey pipeline summary, activity over time, and top-scored opportunities."
    },
    {
      src: "assets/hq-list.png",
      alt: "Job Search HQ List screen",
      caption: "List view keeps To do, In progress, Skipped, and Closed roles organized with Highest score first sorting."
    },
    {
      src: "assets/hq-board.png",
      alt: "Job Search HQ Board screen",
      caption: "Board view groups opportunities by stage with Fit chips, next-step hints, and drag-and-drop moves."
    },
    {
      src: "assets/hq-showcase-drawer.png",
      alt: "Job Search HQ Job Drawer open",
      caption: "The Job Drawer shows Fit score, quoted reasons, matched evidence requirements, and the application stepper."
    },
    {
      src: "assets/hq-search.png",
      alt: "Job Search HQ Search Assistant screen",
      caption: "Search configured public company boards by role keyword, location, and remote preference—nothing added without your yes."
    },
    {
      src: "assets/hq-cvs.png",
      alt: "Job Search HQ Documents and Tailored CVs screen",
      caption: "Review postings against your evidence bank and download clean Word CVs, cover letters, and rationale notes."
    },
    {
      src: "assets/hq-contacts.png",
      alt: "Job Search HQ Contacts screen",
      caption: "Track outreach status and notes for contacts at target companies—recorded locally, never auto-sent."
    }
  ];

  var demoGalleryImg = document.getElementById("demoGalleryImg");
  var demoGalleryCaption = document.getElementById("demoGalleryCaption");
  var demoGalleryTabs = document.querySelectorAll("#demoGalleryTabs button");

  function renderDemoGallery(idx) {
    var screen = DEMO_SCREENS[idx] || DEMO_SCREENS[0];
    if (demoGalleryImg) {
      demoGalleryImg.src = screen.src;
      demoGalleryImg.alt = screen.alt;
    }
    if (demoGalleryCaption) demoGalleryCaption.textContent = screen.caption;
    demoGalleryTabs.forEach(function (tab, i) {
      tab.setAttribute("aria-selected", i === idx ? "true" : "false");
    });
  }

  demoGalleryTabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      renderDemoGallery(Number(tab.getAttribute("data-demo-screen")));
    });
  });

  function openDownload() {
    if (!downloadDialog) return;
    if (copyStatus) copyStatus.textContent = "";
    downloadDialog.showModal();
  }

  function openDemo() {
    if (!demoDialog) return;
    renderDemoGallery(0);
    demoDialog.showModal();
  }

  if (openDownloadBtn) openDownloadBtn.addEventListener("click", openDownload);
  if (footerDownloadBtn) footerDownloadBtn.addEventListener("click", openDownload);
  if (openDemoBtn) openDemoBtn.addEventListener("click", openDemo);
  if (footerDemoBtn) footerDemoBtn.addEventListener("click", openDemo);

  if (jumpOverviewBtn && demoDialog) {
    jumpOverviewBtn.addEventListener("click", function () {
      demoDialog.close();
    });
  }

  document.querySelectorAll("[data-close-dialog]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var id = btn.getAttribute("data-close-dialog");
      var dlg = document.getElementById(id);
      if (dlg) dlg.close();
    });
  });

  [downloadDialog, demoDialog].forEach(function (dlg) {
    if (!dlg) return;
    dlg.addEventListener("click", function (e) {
      if (e.target === dlg) dlg.close();
    });
  });

  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var text = btn.getAttribute("data-copy");
      if (!navigator.clipboard) {
        if (copyStatus) copyStatus.textContent = "Copy manually from the box above.";
        return;
      }
      navigator.clipboard.writeText(text).then(function () {
        if (copyStatus) copyStatus.textContent = "Copied command to clipboard.";
      }).catch(function () {
        if (copyStatus) copyStatus.textContent = "Could not access clipboard.";
      });
    });
  });
})();
