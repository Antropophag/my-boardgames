document.addEventListener("DOMContentLoaded", () => {
  const startYear = 2025;
  const currentYear = new Date().getFullYear();
  document.getElementById("year-range").textContent =
    startYear === currentYear ? startYear : `${startYear}-${currentYear}`;

  function getRatingColor(avg) {
    if (avg > 7.9) return "#186b40";
    if (avg > 6.9) return "#1978b3";
    if (avg > 4.9) return "#5369a2";
    return "#666e75";
  }

  function getColumnCount() {
    if (window.innerWidth < 600) return 2;
    if (window.innerWidth < 900) return 3;
    if (window.innerWidth < 2000) return 4;
    return 5;
  }

  function createGameDiv(game) {
    const div = document.createElement("div");
    div.className = "game";

    const ratingColor = getRatingColor(game.average);
    let weightColor = "#5bda98";
    if (game.averageweight > 4) weightColor = "#df4751";
    else if (game.averageweight > 3) weightColor = "#ff6b26";

    const rank = game.overallrank ?? "—";
    div.innerHTML = `
            <div class="overlay">
              <div class="overlay-content">
                <div class="rating-hex" style="background-color:${ratingColor}">
                  ${game.average.toFixed(1)}
                </div>
                <div class="title-rank">
                  <div class="title">
                    <a href="${game.url}" target="_blank"></a>
                  </div>
                  <div class="rank"><i class="fi-crown"></i> ${rank}</div>
                </div>
              </div>
              <div class="info">
                <p><i class="fi-torso"></i> ${game.minplayers}–${game.maxplayers}</p>
                <p><i class="fi-clock"></i> ${game.playingtime} min</p>
                <p>
                  <i class="fi-puzzle"></i>
                  <span style="color:${weightColor}">
                    ${game.averageweight !== null ? game.averageweight.toFixed(2) : "N/A"}
                  </span> / 5
                </p>
              </div>
              <div class="info-column">
                <p>Players: ${game.minplayers}–${game.maxplayers}</p>
                <p>Playing time: ${game.playingtime} min</p>
                <p>
                  Complexity:
                  <span style="color:${weightColor}">
                    ${game.averageweight !== null ? game.averageweight.toFixed(2) : "N/A"}
                  </span> / 5
                </p>
              </div>
            </div>
          `;
    div.querySelector(".title a").textContent = game.name;
    return div;
  }

  function coverVariants(variants) {
    if (!Array.isArray(variants)) return [];
    return variants.filter(
      (v) =>
        Number.isSafeInteger(v?.width) &&
        v.width > 0 &&
        Number.isSafeInteger(v.height) &&
        v.height > 0 &&
        typeof v.src === "string" &&
        /^\/images\/covers\/[a-f0-9]{64}-[1-9]\d{0,2}\.webp$/.test(v.src),
    );
  }

  function addCover(card, variants, aboveFold, firstRow) {
    if (!variants.length) {
      card.classList.add("missing-cover");
      return;
    }
    const img = new Image();
    img.alt = card.querySelector(".title a").textContent;
    img.width = variants[0].width;
    img.height = variants[0].height;
    img.loading = aboveFold ? "eager" : "lazy";
    if (firstRow) img.fetchPriority = "high";
    img.decoding = "async";
    img.onerror = () => {
      img.remove();
      card.classList.add("missing-cover");
    };
    img.sizes =
      "(min-width: 2000px) 20vw, (min-width: 900px) 25vw, (min-width: 600px) 33.333vw, 50vw";
    img.srcset = variants
      .map(({ src, width }) => `${src} ${width}w`)
      .join(", ");
    img.src = variants[0].src;
    card.prepend(img);
  }

  function renderMosaic(containerId, games, covers) {
    const container = document.getElementById(containerId);
    const cards = games.map((game) => ({
      card: createGameDiv(game),
      variants: coverVariants(covers[game.image]),
    }));

    // Known cover dimensions let us fill the shortest column before any image loads.
    function layout(initial) {
      const heights = Array(getColumnCount()).fill(0);
      const width = window.innerWidth / heights.length;
      const offset = initial ? container.getBoundingClientRect().top : 0;
      for (const { card, variants } of cards) {
        const top = Math.min(...heights);
        const column = heights.indexOf(top);
        const cover = variants[variants.length - 1];
        const height = cover ? width * cover.height / cover.width : width;
        Object.assign(card.style, {
          top: `${top}px`,
          left: `${column * width}px`,
          width: `${width}px`,
          height: `${height}px`,
        });
        heights[column] += height;
        if (initial) {
          const aboveFold = offset + top < window.innerHeight;
          addCover(card, variants, aboveFold, aboveFold && top === 0);
        }
      }
      container.style.height = `${Math.max(...heights)}px`;
    }
    layout(true);
    container.append(...cards.map(({ card }) => card));
    window.addEventListener("resize", () => layout(false));
  }

  async function fetchJson(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) throw new Error(`${url}: ${response.status}`);
    return response.json();
  }

  async function loadAll() {
    try {
      const [games, manifest] = await Promise.all([
        fetchJson("/data/games.json"),
        fetchJson("/images/manifest.json", {
          signal: AbortSignal.timeout?.(5000),
        }).catch((error) => console.warn("Обложки недоступны:", error)),
      ]);
      const covers = manifest?.covers ?? {};
      renderMosaic("ownMosaic", games.own, covers);
      renderMosaic("preMosaic", games.preordered, covers);
      renderMosaic("wishMosaic", games.wishlist, covers);
    } catch (error) {
      console.error("Ошибка загрузки игр:", error);
      document.getElementById("loadingIndicator").style.display = "block";
    } finally {
      document.getElementById("loader")?.remove();
    }
  }

  loadAll();
});
