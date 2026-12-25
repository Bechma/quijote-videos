(() => {
  "use strict";

  const state = {
    catalog: null,
    tab: "part-1", // "part-1" | "part-2" | "both" | "other"
    status: "all", // "all" | "disponible" | "proximamente"
    otherCat: "all", // "all" | "conferencia" | "entrevista" | "difusion"
    query: "",
  };

  const TYPE_LABELS = {
    analisis: { text: "Análisis / Q&A", cls: "badge-type" },
    lectura: { text: "Lectura en voz alta", cls: "badge-reading" },
    conferencia: { text: "Conferencia / Ensayo", cls: "badge-type" },
    entrevista: { text: "Entrevista / Coloquio", cls: "badge-reading" },
    difusion: { text: "Difusión / Aviso", cls: "badge-upcoming" },
  };

  function normalize(str) {
    return (str || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "");
  }

  function formatDate(iso) {
    if (!iso) return "";
    const parts = iso.split("-");
    if (parts.length !== 3) return iso;
    return `${parts[2]}/${parts[1]}/${parts[0]}`;
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else node.setAttribute(k, String(v));
    }
    for (const child of Array.isArray(children) ? children : [children]) {
      if (child === null || child === undefined) continue;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  function renderStats(catalog) {
    const st = catalog.stats;
    const grid = document.getElementById("stats-grid");
    grid.innerHTML = "";

    const p1Pct = st.part_1_total ? Math.round((st.part_1_covered / st.part_1_total) * 100) : 0;
    const p2Pct = st.part_2_total ? Math.round((st.part_2_covered / st.part_2_total) * 100) : 0;
    const totalPct = st.total_entries ? Math.round((st.total_covered / st.total_entries) * 100) : 0;

    const cards = [
      {
        label: "El Quijote I (1605)",
        main: `${st.part_1_covered}`,
        sub: `de ${st.part_1_total} (Prólogo + 52 cap.)`,
        pct: p1Pct,
      },
      {
        label: "El Quijote II (1615)",
        main: `${st.part_2_covered}`,
        sub: `de ${st.part_2_total} (Prólogo + 74 cap.)`,
        pct: p2Pct,
      },
      {
        label: "Vídeos asignados a capítulos",
        main: `${st.assigned_videos}`,
        sub: `en ${st.total_covered} apartados (${totalPct}%)`,
        pct: totalPct,
      },
      {
        label: "Vídeos en la lista de reproducción",
        main: `${st.total_playlist_videos}`,
        sub: `vídeos (${st.other_videos} generales / difusión)`,
        pct: 100,
      },
    ];

    for (const c of cards) {
      grid.appendChild(
        el("div", { class: "stat-card" }, [
          el("div", { class: "stat-label", text: c.label }),
          el("div", { class: "stat-value" }, [
            document.createTextNode(c.main),
            el("small", { text: c.sub }),
          ]),
          el("div", { class: "progress-track" }, [
            el("div", { class: "progress-fill", style: `width: ${c.pct}%` }),
          ]),
        ])
      );
    }

    document.getElementById("count-part-1").textContent = `${st.part_1_covered}/${st.part_1_total}`;
    document.getElementById("count-part-2").textContent = `${st.part_2_covered}/${st.part_2_total}`;
    document.getElementById("count-other").textContent = String(st.other_videos);

    const plUrl = catalog.playlist?.url || "https://www.youtube.com/playlist?list=PLSQJDQsnehkk";
    const plTitle = catalog.playlist?.title || "La edición del Quijote propuesta por Jesús G. Maestro";
    const link = document.getElementById("playlist-link");
    link.href = plUrl;
    link.textContent = plTitle;
    const footerLink = document.getElementById("footer-playlist-link");
    footerLink.href = plUrl;
    footerLink.textContent = plTitle;

    if (catalog.generated_at) {
      const dt = new Date(catalog.generated_at);
      document.getElementById("last-updated").textContent =
        "Actualizado: " + dt.toLocaleDateString("es-ES", {
          year: "numeric",
          month: "short",
          day: "numeric",
        });
    }
  }

  function renderVideoCard(v) {
    const typeInfo = TYPE_LABELS[v.video_type] || TYPE_LABELS.analisis;

    const thumb = el(
      "a",
      {
        class: "thumb-wrap",
        href: v.url,
        target: "_blank",
        rel: "noopener noreferrer",
        "aria-label": `Ver vídeo: ${v.title}`,
      },
      [
        el("img", { src: v.thumbnail, alt: v.title, loading: "lazy" }),
        v.duration_text ? el("span", { class: "duration-tag", text: v.duration_text }) : null,
      ]
    );

    const metaItems = [el("span", { class: `badge ${typeInfo.cls}`, text: typeInfo.text })];
    if (v.publish_date) {
      metaItems.push(el("span", { text: formatDate(v.publish_date) }));
    }
    if (v.has_transcript) {
      metaItems.push(el("span", { text: "Transcripción disponible" }));
    }

    const detailsChildren = [];
    if (v.evidence) {
      const src = v.evidence_source ? ` (${v.evidence_source})` : "";
      detailsChildren.push(
        el("p", {}, [
          el("strong", { text: `Referencia detectada${src}: ` }),
          document.createTextNode(v.evidence),
        ])
      );
    }
    if (v.transcript_excerpt) {
      detailsChildren.push(
        el("p", {}, [
          el("strong", { text: "Inicio de la transcripción: " }),
          document.createTextNode(v.transcript_excerpt),
        ])
      );
    }

    const detailsNode =
      detailsChildren.length > 0
        ? el("details", { class: "evidence-details" }, [
            el("summary", { text: "Ver referencia y extracto de transcripción" }),
            el("div", { class: "evidence-box" }, detailsChildren),
          ])
        : null;

    const body = el("div", { class: "video-body" }, [
      el("div", { class: "video-meta-row" }, metaItems),
      el("h3", { class: "video-title" }, [
        el("a", {
          href: v.url,
          target: "_blank",
          rel: "noopener noreferrer",
          text: v.title,
        }),
      ]),
      v.summary ? el("p", { class: "video-summary", text: v.summary }) : null,
      el("div", { class: "video-actions" }, [
        el("a", {
          class: "btn-watch",
          href: v.url,
          target: "_blank",
          rel: "noopener noreferrer",
          text: "▶ Ver en YouTube",
        }),
      ]),
      detailsNode,
    ]);

    return el("article", { class: "video-card" }, [thumb, body]);
  }

  function matchesQuery(entry, q) {
    if (!q) return true;
    const haystack = [
      entry.label,
      entry.short_ref,
      entry.roman,
      String(entry.number),
      entry.title,
      ...(entry.videos || []).flatMap((v) => [v.title, v.summary, v.evidence]),
    ]
      .filter(Boolean)
      .join(" ");
    return normalize(haystack).includes(q);
  }

  function renderPartSection(part, q) {
    const filtered = part.entries.filter((entry) => {
      if (state.status !== "all" && entry.status !== state.status) return false;
      return matchesQuery(entry, q);
    });

    const section = el("section", { class: "part-section" });
    section.appendChild(
      el("div", { class: "part-header" }, [
        el("div", {}, [
          el("h2", { text: `El Quijote ${part.id} · ${part.title}` }),
          el("p", { class: "part-subtitle", text: part.full_title }),
        ]),
        el("span", {
          class: "part-meta",
          text: `${part.available_entries} de ${part.total_entries} con vídeo (${part.assigned_videos} vídeos)`,
        }),
      ])
    );

    if (filtered.length === 0) {
      section.appendChild(
        el("div", {
          class: "empty-state",
          text: "No hay capítulos que coincidan con el filtro o la búsqueda actual.",
        })
      );
      return section;
    }

    const list = el("div", { class: "chapters-list" });
    for (const entry of filtered) {
      const available = entry.status === "disponible";
      const badge = available
        ? el("span", {
            class: "badge badge-available",
            text: entry.videos.length > 1 ? `${entry.videos.length} vídeos` : "Disponible",
          })
        : el("span", { class: "badge badge-upcoming", text: "Próximamente" });

      const card = el("article", {
        class: `chapter-card ${available ? "is-available" : "is-upcoming"}`,
        id: entry.key,
      });

      card.appendChild(
        el("div", { class: "chapter-head" }, [
          el("div", {}, [
            el("div", { class: "chapter-heading-group" }, [
              el("span", { class: "chapter-ref", text: entry.label }),
              el("span", { class: "chapter-code", text: entry.short_ref }),
            ]),
            el("p", { class: "chapter-epigraph", text: entry.title }),
          ]),
          badge,
        ])
      );

      if (available) {
        card.appendChild(
          el(
            "div",
            { class: "video-stack" },
            entry.videos.map((v) => renderVideoCard(v))
          )
        );
      }

      list.appendChild(card);
    }

    section.appendChild(list);
    return section;
  }

  function renderOtherSection(otherVideos, q) {
    const filtered = otherVideos.filter((v) => {
      if (state.otherCat !== "all" && v.video_type !== state.otherCat) return false;
      if (!q) return true;
      return normalize([v.title, v.summary, v.transcript_excerpt].join(" ")).includes(q);
    });

    const section = el("section", { class: "part-section" });
    section.appendChild(
      el("div", { class: "part-header" }, [
        el("div", {}, [
          el("h2", {
            text: `Otros vídeos de «${state.catalog?.playlist?.title || "La edición del Quijote propuesta por Jesús G. Maestro"}»`,
          }),
          el("p", {
            class: "part-subtitle",
            text: "Presentaciones, conferencias, entrevistas y avisos editoriales no ligados a un capítulo único.",
          }),
        ]),
        el("span", { class: "part-meta", text: `${filtered.length} vídeos` }),
      ])
    );

    if (filtered.length === 0) {
      section.appendChild(
        el("div", {
          class: "empty-state",
          text: "No hay vídeos que coincidan con el filtro actual.",
        })
      );
      return section;
    }

    const grid = el("div", { class: "other-grid" });
    for (const v of filtered) {
      const typeInfo = TYPE_LABELS[v.video_type] || TYPE_LABELS.difusion;
      grid.appendChild(
        el("article", { class: "other-card" }, [
          el(
            "a",
            {
              class: "thumb-wrap",
              href: v.url,
              target: "_blank",
              rel: "noopener noreferrer",
            },
            [
              el("img", { src: v.thumbnail, alt: v.title, loading: "lazy" }),
              v.duration_text ? el("span", { class: "duration-tag", text: v.duration_text }) : null,
            ]
          ),
          el("div", { class: "other-card-body" }, [
            el("div", { class: "video-meta-row" }, [
              el("span", { class: `badge ${typeInfo.cls}`, text: typeInfo.text }),
              v.publish_date ? el("span", { text: formatDate(v.publish_date) }) : null,
            ]),
            el("h3", { class: "video-title" }, [
              el("a", {
                href: v.url,
                target: "_blank",
                rel: "noopener noreferrer",
                text: v.title,
              }),
            ]),
            v.summary ? el("p", { class: "video-summary", text: v.summary }) : null,
          ]),
        ])
      );
    }

    section.appendChild(grid);
    return section;
  }

  function render() {
    if (!state.catalog) return;
    const root = document.getElementById("app-root");
    root.innerHTML = "";
    const q = normalize(state.query.trim());

    const isOther = state.tab === "other";
    document.getElementById("status-pills").classList.toggle("hidden", isOther);
    document.getElementById("other-pills").classList.toggle("hidden", !isOther);

    const [part1, part2] = state.catalog.parts;

    if (state.tab === "part-1") {
      root.appendChild(renderPartSection(part1, q));
    } else if (state.tab === "part-2") {
      root.appendChild(renderPartSection(part2, q));
    } else if (state.tab === "both") {
      root.appendChild(renderPartSection(part1, q));
      root.appendChild(renderPartSection(part2, q));
    } else {
      root.appendChild(renderOtherSection(state.catalog.other_videos || [], q));
    }
  }

  function bindEvents() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.tab = btn.dataset.tab;
        document.querySelectorAll(".tab").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", String(active));
        });
        render();
      });
    });

    document.querySelectorAll("#status-pills .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.status = btn.dataset.status;
        document.querySelectorAll("#status-pills .pill").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        render();
      });
    });

    document.querySelectorAll("#other-pills .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.otherCat = btn.dataset.otherCat;
        document.querySelectorAll("#other-pills .pill").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        render();
      });
    });

    const input = document.getElementById("search-input");
    input.addEventListener("input", () => {
      state.query = input.value;
      render();
    });
  }

  async function init() {
    bindEvents();
    try {
      if (window.QUIJOTE_CATALOG) {
        state.catalog = window.QUIJOTE_CATALOG;
      } else {
        const resp = await fetch("data/catalog.json");
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        state.catalog = await resp.json();
      }
      renderStats(state.catalog);
      render();
    } catch (err) {
      document.getElementById("app-root").innerHTML =
        `<div class="empty-state">No se pudo cargar el catálogo (<code>data/catalog.json</code>): ${err.message}</div>`;
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
