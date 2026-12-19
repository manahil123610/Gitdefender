/* GitDefender frontend: vanilla JS, no frameworks, no external libraries. */
(function () {
  "use strict";

  function $(id) { return document.getElementById(id); }

  var form = $("analyze-form");
  var prInput = $("pr-url");
  var analyzeBtn = $("analyze-btn");
  var analyzeBtnLabel = $("analyze-btn-label");
  var uploadBtn = $("upload-btn");
  var fileInput = $("diff-file");
  var demoBtn = $("demo-btn");
  var statusRegion = $("status-region");
  var demoNote = $("demo-note");
  var fileList = $("file-list");
  var filesEmpty = $("files-empty");
  var filesCount = $("files-count");
  var repoSource = $("repo-source");
  var repoStats = $("repo-stats");
  var diffView = $("diff-view");
  var diffFileName = $("diff-file-name");
  var emptyState = $("empty-state");
  var scoreValue = $("score-value");
  var scoreLabel = $("score-label");
  var scoreArc = $("score-arc");
  var riskSection = $("risk-section");
  var riskStatus = $("risk-status");
  var breakdown = $("breakdown");
  var traceList = $("trace-list");
  var traceEmpty = $("trace-empty");
  var traceCount = $("trace-count");
  var findingsList = $("findings-list");
  var findingsEmpty = $("findings-empty");
  var findingsCount = $("findings-count");
  var downloadReport = $("download-report");
  var reportEmpty = $("report-empty");
  var fullReport = $("full-report");
  var fullReportText = $("full-report-text");
  var systemState = $("system-state");
  var systemStateText = $("system-state-text");
  var agentLiveIndicator = $("agent-live-indicator");
  var agentLiveText = $("agent-live-text");
  var agentMapNote = $("agent-map-note");

  var SEVERITY_RANK = { high: 0, medium: 1, low: 2 };
  var AGENT_ORDER = ["repo", "review", "security", "testing", "risk", "report"];
  var PARALLEL_AGENTS = ["review", "security", "testing"];
  var AGENT_LABEL = {
    repo: "Repository agent",
    review: "Review agent",
    security: "Security agent",
    testing: "Testing agent",
    risk: "Risk agent",
    report: "Reporting agent"
  };
  var AGENT_KEYS = {
    repo: "repo",
    "repo agent": "repo",
    "repository agent": "repo",
    review: "review",
    "review agent": "review",
    security: "security",
    "security agent": "security",
    testing: "testing",
    "testing agent": "testing",
    risk: "risk",
    "risk agent": "risk",
    report: "report",
    "report agent": "report",
    "reporting agent": "report"
  };
  var RECHECK_LABEL = "re-check 1: low-confidence finding returned to Security agent";

  var KEYWORDS = /^(?:def|class|return|import|from|if|elif|else|for|while|try|except|finally|with|as|pass|raise|in|not|and|or|is|None|True|False|lambda|yield|async|await|global|nonlocal|assert|del|break|continue|const|let|var|function|new|this|typeof|instanceof|export|default|require|SELECT|FROM|WHERE|INSERT|UPDATE|DELETE|CREATE|TABLE|JOIN|ON|AND|OR|VALUES|INTO|SET|DROP|ALTER|UNION|LIMIT|ORDER|BY|GROUP|HAVING)$/;
  var BUILTINS = /^(?:print|len|range|str|int|float|bool|dict|list|tuple|set|open|enumerate|zip|super|self|os|sys|subprocess|sqlite3|requests|json|re|time)$/;
  var TOKEN_RE = /(#[^\n]*|\/\/[^\n]*)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\b(\d+(?:\.\d+)?)\b|\b([A-Za-z_][A-Za-z0-9_]*)\b/g;

  var prefersReducedMotion = false;
  try {
    prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch (err) { /* older browsers */ }

  var state = {
    running: false,
    finished: false,
    hadError: false,
    source: null,
    reportUrl: null,
    progressStrip: null,
    result: null,
    files: [],
    fileItems: [],
    selectedIndex: -1,
    focusIndex: 0,
    agentStates: {},
    agentEvents: 0
  };

  /* ---------- agent command center ---------- */

  var agentCards = {};
  AGENT_ORDER.forEach(function (key) {
    var card = document.querySelector('.agent-card[data-agent="' + key + '"]');
    if (!card) return;
    var head = card.querySelector(".agent-card-head");
    var status = card.querySelector("[data-agent-status]");
    var critical = document.createElement("span");
    critical.className = "agent-critical";
    critical.hidden = true;
    if (head && status) head.insertBefore(critical, status);
    var latest = document.createElement("p");
    latest.className = "agent-latest";
    latest.hidden = true;
    var role = card.querySelector(".agent-role");
    if (role) role.insertAdjacentElement("afterend", latest);
    agentCards[key] = {
      card: card,
      status: status,
      statusText: card.querySelector("[data-agent-status-text]"),
      events: card.querySelector("[data-agent-events]"),
      count: card.querySelector("[data-agent-count]"),
      output: card.querySelector(".agent-output"),
      latest: latest,
      critical: critical
    };
  });

  var mapLinks = Array.prototype.slice.call(document.querySelectorAll("[data-map-link]"));
  var mapNodes = {};
  AGENT_ORDER.forEach(function (key) {
    mapNodes[key] = document.querySelector('[data-map-agent="' + key + '"]');
  });
  var mapParticlesLayer = document.querySelector(".map-particles");
  var recheckLabel = document.querySelector(".map-recheck-label");
  var SVG_NS = "http://www.w3.org/2000/svg";
  var XLINK_NS = "http://www.w3.org/1999/xlink";

  function agentKey(name) {
    var key = String(name || "").trim().toLowerCase();
    return AGENT_KEYS[key] || "";
  }

  function agentName(name) {
    var key = agentKey(name);
    if (key) return AGENT_LABEL[key];
    return String(name || "Agent").trim() || "Agent";
  }

  function setSystem(mode, text) {
    systemState.dataset.state = mode;
    systemStateText.textContent = text;
  }

  function setLive(mode, text) {
    agentLiveIndicator.dataset.state = mode;
    agentLiveText.textContent = text;
  }

  function setMapNote(text) {
    agentMapNote.textContent = text;
  }

  function mapLinkKey(link) {
    return link.getAttribute("data-map-link") || "";
  }

  function svgNode(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (name) {
        node.setAttribute(name, attrs[name]);
      });
    }
    return node;
  }

  function removeLinkParticles(link) {
    if (!mapParticlesLayer) return;
    var group = mapParticlesLayer.querySelector('[data-particles="' + mapLinkKey(link) + '"]');
    if (group) group.remove();
  }

  function spawnLinkParticles(link) {
    if (!mapParticlesLayer || prefersReducedMotion || !link.id) return;
    var key = mapLinkKey(link);
    if (mapParticlesLayer.querySelector('[data-particles="' + key + '"]')) return;
    var length = 260;
    try {
      length = link.getTotalLength();
    } catch (err) { /* keep a sensible default duration */ }
    var duration = Math.max(1.5, Math.min(3.4, length / 95));
    var count = length > 280 ? 3 : 2;
    var group = svgNode("g", {
      "class": "map-particle-group",
      "data-particles": key,
      "aria-hidden": "true"
    });
    for (var i = 0; i < count; i += 1) {
      var soft = count > 2 && i === count - 1;
      var particle = svgNode("circle", {
        "class": "map-particle" + (soft ? " is-soft" : ""),
        "r": soft ? "1.5" : "2.1"
      });
      var begin = -((duration / count) * i + 0.15);
      var motion = svgNode("animateMotion", {
        "dur": duration.toFixed(2) + "s",
        "repeatCount": "indefinite",
        "begin": begin.toFixed(2) + "s",
        "rotate": "auto"
      });
      var mpath = svgNode("mpath", { "href": "#" + link.id });
      mpath.setAttributeNS(XLINK_NS, "xlink:href", "#" + link.id);
      motion.append(mpath);
      particle.append(motion);
      group.append(particle);
    }
    mapParticlesLayer.append(group);
  }

  function activateLinks(targetKey) {
    mapLinks.forEach(function (link) {
      if (link.getAttribute("data-target") !== targetKey) return;
      if (mapLinkKey(link) === "recheck") return;
      link.classList.remove("is-complete", "is-error");
      link.classList.add("is-active");
      spawnLinkParticles(link);
    });
  }

  function completeLinks(targetKey) {
    mapLinks.forEach(function (link) {
      if (link.getAttribute("data-target") !== targetKey) return;
      if (mapLinkKey(link) === "recheck") return;
      link.classList.add("is-active", "is-complete");
      link.classList.remove("is-error");
      removeLinkParticles(link);
    });
  }

  function failLinks(targetKey) {
    mapLinks.forEach(function (link) {
      if (link.getAttribute("data-target") !== targetKey) return;
      if (mapLinkKey(link) === "recheck") return;
      if (!link.classList.contains("is-active") && !link.classList.contains("is-complete")) return;
      link.classList.remove("is-active", "is-complete");
      link.classList.add("is-error");
      removeLinkParticles(link);
    });
  }

  function activateRecheck() {
    mapLinks.forEach(function (link) {
      if (mapLinkKey(link) !== "recheck") return;
      link.classList.remove("is-complete", "is-error");
      link.classList.add("is-active");
      spawnLinkParticles(link);
    });
    if (recheckLabel) {
      recheckLabel.classList.remove("is-complete");
      recheckLabel.classList.add("is-active");
    }
  }

  function completeRecheck() {
    mapLinks.forEach(function (link) {
      if (mapLinkKey(link) !== "recheck") return;
      link.classList.add("is-active", "is-complete");
      link.classList.remove("is-error");
      removeLinkParticles(link);
    });
    if (recheckLabel) {
      recheckLabel.classList.remove("is-active");
      recheckLabel.classList.add("is-complete");
    }
  }

  function setAgentState(key, mode) {
    var c = agentCards[key];
    state.agentStates[key] = mode;
    if (c) {
      c.card.dataset.state = mode;
      if (c.statusText) {
        c.statusText.textContent =
          mode === "running" ? "Running" :
          mode === "done" ? "Complete" :
          mode === "alert" ? "High findings" :
          mode === "error" ? "Failed" : "Queued";
      }
    }
    var node = mapNodes[key];
    if (node) {
      node.classList.toggle("is-running", mode === "running");
      node.classList.toggle("is-done", mode === "done");
      node.classList.toggle("is-alert", mode === "alert");
      node.classList.toggle("is-error", mode === "error");
    }
    if (mode === "done" || mode === "alert") {
      completeLinks(key);
    } else if (mode === "error") {
      failLinks(key);
    }
  }

  function beginAgent(key) {
    if (state.agentStates[key] === "running") return;
    setAgentState(key, "running");
    activateLinks(key);
    setLive("running", AGENT_LABEL[key] + " working");
    setMapNote(AGENT_LABEL[key] + " is working");
  }

  function addAgentEvent(key, event) {
    var c = agentCards[key];
    if (!c || !c.events) return;
    var empty = c.events.querySelector(".agent-event-empty");
    if (empty) empty.remove();
    var item = el("li", "agent-event" + (event.recheck ? " recheck" : ""));
    var top = el("div", "agent-event-top");
    top.append(el("span", "agent-event-tool", event.tool || "agent"));
    top.append(el("span", "agent-event-duration", formatMs(event.duration_ms)));
    item.append(top);
    item.append(el("p", "agent-event-summary", event.summary || ""));
    c.events.append(item);
    var count = c.events.children.length;
    if (c.count) c.count.textContent = count + (count === 1 ? " event" : " events");
    if (c.latest) {
      c.latest.textContent = event.summary || "";
      c.latest.hidden = !event.summary;
    }
  }

  function resetAgentOutputs() {
    AGENT_ORDER.forEach(function (key) {
      var c = agentCards[key];
      if (!c || !c.events) return;
      c.events.replaceChildren();
      c.events.append(el("li", "agent-event-empty", "No events yet."));
      if (c.count) c.count.textContent = "0 events";
      if (c.latest) {
        c.latest.hidden = true;
        c.latest.textContent = "";
      }
    });
  }

  function resetAgents() {
    AGENT_ORDER.forEach(function (key) {
      setAgentState(key, "idle");
      var c = agentCards[key];
      if (!c) return;
      c.card.dataset.critical = "false";
      if (c.critical) {
        c.critical.hidden = true;
        c.critical.textContent = "";
      }
      if (c.output) c.output.open = false;
    });
    resetAgentOutputs();
    mapLinks.forEach(function (link) {
      link.classList.remove("is-active", "is-complete", "is-error");
      removeLinkParticles(link);
    });
    if (mapParticlesLayer) mapParticlesLayer.replaceChildren();
    if (recheckLabel) recheckLabel.classList.remove("is-active", "is-complete");
    AGENT_ORDER.forEach(function (key) {
      var node = mapNodes[key];
      if (node) node.classList.remove("is-running", "is-done", "is-alert", "is-error");
    });
    setLive("idle", "Ready");
    setMapNote("Waiting for an analysis");
  }

  function parallelDone() {
    return PARALLEL_AGENTS.every(function (key) {
      return state.agentStates[key] === "done" || state.agentStates[key] === "error" || state.agentStates[key] === "alert";
    });
  }

  function handleAgentEvent(event) {
    var key = agentKey(event.agent);
    if (!key) return;
    addAgentEvent(key, event);

    if (event.recheck) {
      setAgentState("security", "done");
      completeRecheck();
      beginAgent("report");
      return;
    }

    setAgentState(key, event.status === "error" ? "error" : "done");

    if (key === "repo") {
      PARALLEL_AGENTS.forEach(beginAgent);
      setLive("running", "Review, Security and Testing agents working in parallel");
      setMapNote("Parallel review, security and testing");
    } else if (PARALLEL_AGENTS.indexOf(key) !== -1) {
      if (parallelDone()) beginAgent("risk");
    } else if (key === "risk") {
      if (String(event.summary || "").indexOf("sending low-confidence findings back") !== -1) {
        activateRecheck();
        setAgentState("security", "running");
        setLive("running", "Security agent re-checking low-confidence findings");
        setMapNote("Risk agent sent low-confidence findings back to Security");
      } else {
        beginAgent("report");
      }
    } else if (key === "report") {
      setLive("done", "Analysis complete");
      setMapNote("Analysis complete");
    }
  }

  function finishAgents(result) {
    var highByKey = {};
    (result.findings || []).forEach(function (finding) {
      var key = agentKey(finding.agent);
      if (key && String(finding.severity).toLowerCase() === "high") {
        highByKey[key] = (highByKey[key] || 0) + 1;
      }
    });

    AGENT_ORDER.forEach(function (key) {
      var c = agentCards[key];
      var high = highByKey[key] || 0;
      if (c && c.critical) {
        c.critical.hidden = high === 0;
        c.critical.textContent = high ? high + " high" : "";
        c.card.dataset.critical = high ? "true" : "false";
      }
      var current = state.agentStates[key];
      if (current === "running" || current === "idle") {
        setAgentState(key, high ? "alert" : "done");
      } else if (high) {
        setAgentState(key, "alert");
      }
    });

    var findings = (result.findings || []).length;
    setLive("done", "Analysis complete");
    setSystem("done", "Analysis complete");
    setMapNote("Analysis complete · " + findings + (findings === 1 ? " finding" : " findings"));
  }

  function markAgentsError() {
    AGENT_ORDER.forEach(function (key) {
      if (state.agentStates[key] === "running") setAgentState(key, "error");
    });
    setLive("error", "Analysis failed");
    setSystem("error", "Analysis failed");
    setMapNote("Analysis stopped before completion");
  }

  /* ---------- helpers ---------- */

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function formatMs(value) {
    var ms = Number(value);
    if (!isFinite(ms) || ms < 0) ms = 0;
    return Math.round(ms) + " ms";
  }

  function highlightInto(target, text) {
    var src = String(text === undefined || text === null ? "" : text);
    var last = 0;
    var match;
    TOKEN_RE.lastIndex = 0;
    while ((match = TOKEN_RE.exec(src))) {
      if (match.index > last) target.append(document.createTextNode(src.slice(last, match.index)));
      var cls = match[1] ? "tok-com" : match[2] ? "tok-str" : match[3] ? "tok-num" : "";
      if (!cls && match[4]) {
        var word = match[4];
        if (KEYWORDS.test(word)) cls = "tok-kw";
        else if (BUILTINS.test(word)) cls = "tok-builtin";
        else if (/^\s*\(/.test(src.slice(match.index + word.length))) cls = "tok-fn";
      }
      if (cls) {
        var span = document.createElement("span");
        span.className = cls;
        span.textContent = match[0];
        target.append(span);
      } else {
        target.append(document.createTextNode(match[0]));
      }
      last = match.index + match[0].length;
    }
    if (last < src.length) target.append(document.createTextNode(src.slice(last)));
  }

  /* ---------- status strips ---------- */

  function clearStrips() {
    statusRegion.replaceChildren();
    state.progressStrip = null;
  }

  function addStrip(text, className) {
    var strip = el("div", "strip " + (className || ""), text);
    statusRegion.append(strip);
    return strip;
  }

  function showError(reason) {
    var text = String(reason || "unknown error").trim();
    text = text.replace(/[.\s]+$/, "");
    state.hadError = true;
    document.body.classList.remove("analysis-complete");
    document.body.classList.add("analysis-error");
    if (state.agentEvents === 0) {
      resetAgents();
      setLive("error", "Analysis failed");
      setSystem("error", "Analysis failed");
      setMapNote("Analysis stopped before completion");
    } else {
      markAgentsError();
    }
    addStrip("Analysis failed: " + text + ".", "strip-error");
  }

  function errorDetail(data, fallback) {
    if (data && typeof data.error === "string") return data.error;
    if (data && typeof data.detail === "string") return data.detail;
    if (data && Array.isArray(data.detail)) {
      var parts = data.detail.map(function (item) {
        return item && item.msg ? String(item.msg) : "";
      }).filter(Boolean);
      if (parts.length) return parts.join("; ");
    }
    return fallback;
  }

  /* ---------- run lifecycle ---------- */

  function setControls() {
    analyzeBtn.disabled = state.running;
    if (analyzeBtnLabel) analyzeBtnLabel.textContent = state.running ? "Analyzing\u2026" : "Analyze";
    uploadBtn.disabled = state.running;
    demoBtn.disabled = state.running;
    prInput.disabled = state.running;
  }

  function closeSource() {
    if (state.source) {
      try { state.source.abort(); } catch (err) { /* already closed */ }
      state.source = null;
    }
  }

  function setScoreArc(score) {
    var length = 2 * Math.PI * 52;
    scoreArc.style.strokeDasharray = length.toFixed(2);
    scoreArc.style.strokeDashoffset = (length * (1 - score / 100)).toFixed(2);
  }

  function resetForRun() {
    closeSource();
    state.finished = false;
    state.hadError = false;
    state.result = null;
    state.files = [];
    state.fileItems = [];
    state.selectedIndex = -1;
    state.focusIndex = 0;
    state.agentEvents = 0;
    document.body.classList.remove("analysis-running", "analysis-complete", "analysis-error");
    clearStrips();
    demoNote.hidden = true;
    demoNote.textContent = "";

    scoreValue.textContent = "\u2014";
    scoreValue.setAttribute("aria-label", "Risk score not available yet");
    scoreLabel.textContent = "No analysis yet";
    scoreArc.style.strokeDashoffset = (2 * Math.PI * 52).toFixed(2);
    riskSection.dataset.risk = "idle";
    riskStatus.textContent = "Awaiting";
    breakdown.replaceChildren();

    traceList.replaceChildren();
    traceCount.textContent = "0";
    traceEmpty.hidden = false;

    findingsList.replaceChildren();
    findingsCount.textContent = "0";
    findingsEmpty.hidden = false;
    findingsEmpty.textContent = "No findings yet.";

    if (state.reportUrl) {
      URL.revokeObjectURL(state.reportUrl);
      state.reportUrl = null;
    }
    downloadReport.hidden = true;
    downloadReport.removeAttribute("href");
    downloadReport.removeAttribute("download");
    reportEmpty.hidden = false;
    fullReport.hidden = true;
    fullReport.open = false;
    fullReportText.textContent = "";

    repoSource.textContent = "Awaiting input";
    repoStats.textContent = "\u2014";
    filesCount.textContent = "0";
    fileList.replaceChildren();
    filesEmpty.textContent = "No files yet.";
    filesEmpty.hidden = false;
    diffView.replaceChildren();
    diffView.hidden = true;
    diffFileName.textContent = "";
    emptyState.hidden = false;

    resetAgents();
  }

  function endRun() {
    if (state.progressStrip) {
      state.progressStrip.remove();
      state.progressStrip = null;
    }
    state.running = false;
    document.body.classList.remove("analysis-running");
    if (state.hadError) document.body.classList.add("analysis-error");
    else if (state.finished) document.body.classList.add("analysis-complete");
    setControls();
  }

  function parseSseBlock(block) {
    var eventName = "message";
    var dataLines = [];
    block.split(/\r\n|\n|\r/).forEach(function (line) {
      if (!line || line.charAt(0) === ":") return;
      var colon = line.indexOf(":");
      var field = colon === -1 ? line : line.slice(0, colon);
      var value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.charAt(0) === " ") value = value.slice(1);
      if (field === "event") eventName = value;
      else if (field === "data") dataLines.push(value);
    });
    if (!dataLines.length) return null;
    var payload;
    try {
      payload = JSON.parse(dataLines.join("\n"));
    } catch (err) {
      return null;
    }
    return { event: eventName, data: payload };
  }

  function handleSseEvent(event) {
    if (!event) return true;
    if (event.event === "agent") {
      appendTrace(event.data);
    } else if (event.event === "result") {
      renderResult(event.data || {});
    } else if (event.event === "error") {
      state.finished = true;
      closeSource();
      endRun();
      var message = event.data && (event.data.message || event.data.error);
      showError(message || "the analysis did not finish");
      return false;
    } else if (event.event === "done") {
      if (!state.finished) {
        state.finished = true;
        closeSource();
        endRun();
      }
      return false;
    }
    return !state.finished;
  }

  function readEvents(response, controller) {
    var reader = response.body.getReader();
    var decoder = new TextDecoder();
    var buffer = "";

    function drain(final) {
      while (!state.finished) {
        var match = /\r\n\r\n|\n\n|\r\r/.exec(buffer);
        if (!match) break;
        var block = buffer.slice(0, match.index);
        buffer = buffer.slice(match.index + match[0].length);
        var event = parseSseBlock(block);
        if (event && !handleSseEvent(event)) return;
      }
      if (final && !state.finished && buffer.trim()) {
        var last = parseSseBlock(buffer);
        buffer = "";
        if (last && !handleSseEvent(last)) return;
      }
      if (final && !state.finished) {
        state.finished = true;
        endRun();
        showError("the analysis stream was interrupted before the analysis finished");
      }
    }

    function pump() {
      return reader.read().then(function (chunk) {
        if (state.finished || state.source !== controller) return;
        if (chunk.done) {
          buffer += decoder.decode();
          drain(true);
          return;
        }
        buffer += decoder.decode(chunk.value, { stream: true });
        drain(false);
        if (state.finished || state.source !== controller) return;
        return pump();
      });
    }

    return pump();
  }

  function startAnalysis(options) {
    if (state.running) return;
    resetForRun();
    state.running = true;
    document.body.classList.add("analysis-running");
    setControls();
    setSystem("running", "Analyzing");
    beginAgent("repo");
    var progress = addStrip("Analysis running.", "strip-progress");
    state.progressStrip = progress;

    var controller = new AbortController();
    state.source = controller;
    options.signal = controller.signal;

    fetch("/api/analyze", options).then(function (response) {
      if (!response.ok) {
        if (state.source === controller) state.source = null;
        return response.json().catch(function () { return null; }).then(function (data) {
          endRun();
          showError(errorDetail(data, "server returned HTTP " + response.status));
        });
      }
      if (!response.body || !response.body.getReader) {
        if (state.source === controller) state.source = null;
        endRun();
        showError("this browser cannot read streamed responses");
        return;
      }
      return readEvents(response, controller);
    }).catch(function (err) {
      if (err && err.name === "AbortError") return;
      if (state.source !== controller || state.finished) return;
      state.finished = true;
      endRun();
      showError("could not reach the server");
    });
  }

  /* ---------- result rendering ---------- */

  function normalizeLines(rawLines) {
    return (Array.isArray(rawLines) ? rawLines : []).map(function (line) {
      if (!line || typeof line !== "object") {
        return { type: "context", old_line: null, new_line: null, text: "" };
      }
      if (line.type) return line;
      var kind = line.t === "+" ? "add" : line.t === "-" ? "remove" : "context";
      return {
        type: kind,
        old_line: null,
        new_line: line.n !== undefined && line.n !== null ? line.n : null,
        text: line.x !== undefined && line.x !== null ? String(line.x) : ""
      };
    });
  }

  function normalizeFiles(result) {
    var rawFiles = Array.isArray(result.files) ? result.files : [];
    var diffLines = result.diff_lines;
    var files = [];
    if (!rawFiles.length && diffLines && typeof diffLines === "object" && !Array.isArray(diffLines)) {
      rawFiles = Object.keys(diffLines);
    }
    if (rawFiles.some(function (file) { return typeof file === "string"; })) {
      rawFiles.forEach(function (path) {
        if (typeof path !== "string") return;
        files.push({
          path: path,
          status: "modified",
          lines: normalizeLines(diffLines && !Array.isArray(diffLines) ? diffLines[path] : []),
          binary: false,
          skipped_reason: "",
          findings: [],
          inDiff: true
        });
      });
      if (diffLines && typeof diffLines === "object" && !Array.isArray(diffLines)) {
        Object.keys(diffLines).forEach(function (path) {
          if (files.some(function (file) { return file.path === path; })) return;
          files.push({
            path: path,
            status: "modified",
            lines: normalizeLines(diffLines[path]),
            binary: false,
            skipped_reason: "",
            findings: [],
            inDiff: true
          });
        });
      }
    } else {
      var diffEntries = Array.isArray(diffLines) ? diffLines : [];
      var diffByPath = {};
      diffEntries.forEach(function (entry) {
        if (entry && typeof entry === "object" && entry.path) diffByPath[entry.path] = entry;
      });
      var sourceFiles = rawFiles.length ? rawFiles : diffEntries;
      files = sourceFiles.map(function (file) {
        if (!file || typeof file !== "object") file = {};
        var match = diffByPath[file.path || ""] || {};
        return {
          path: file.path || match.path || "",
          status: file.status || match.status || "modified",
          lines: normalizeLines(file.lines || match.lines || []),
          binary: !!(file.binary || match.binary),
          skipped_reason: file.skipped_reason || match.skipped_reason || "",
          findings: [],
          inDiff: true
        };
      });
    }
    var byPath = {};
    files.forEach(function (file) { byPath[file.path] = file; });
    (result.findings || []).forEach(function (finding) {
      var key = finding.file || "";
      var target = byPath[key] || byPath[key.replace(/^\.?\//, "")];
      if (target) {
        target.findings.push(finding);
      } else {
        var extra = {
          path: key || "(unknown file)",
          status: "not in diff",
          lines: [],
          binary: false,
          skipped_reason: "",
          findings: [finding],
          inDiff: false
        };
        files.push(extra);
        byPath[extra.path] = extra;
      }
    });
    return files;
  }

  function renderResult(result) {
    state.result = result;
    renderRisk(result);
    renderTrace(result.trace || []);
    finishAgents(result);

    var files = normalizeFiles(result);
    state.files = files;
    renderFiles();

    if (files.length) {
      var initial = 0;
      var most = -1;
      for (var i = 0; i < files.length; i++) {
        if (files[i].findings.length > most) {
          most = files[i].findings.length;
          initial = i;
        }
      }
      selectFile(initial);
    } else {
      state.selectedIndex = -1;
      renderDiff(null);
    }

    renderFindings(result.findings || []);
    renderRepoFacts(result);

    if (state.reportUrl) {
      URL.revokeObjectURL(state.reportUrl);
      state.reportUrl = null;
    }
    if (result.report_markdown) {
      var reportBlob = new Blob([String(result.report_markdown)], { type: "text/markdown;charset=utf-8" });
      state.reportUrl = URL.createObjectURL(reportBlob);
      downloadReport.href = state.reportUrl;
      downloadReport.download = "gitdefender-report.md";
      downloadReport.hidden = false;
      reportEmpty.hidden = true;
    } else {
      downloadReport.hidden = true;
      downloadReport.removeAttribute("href");
      downloadReport.removeAttribute("download");
      reportEmpty.hidden = false;
    }
    fullReportText.textContent = result.report_markdown || "";
    fullReport.hidden = !result.report_markdown;
    fullReport.open = false;

    if (result.recorded_at) {
      demoNote.textContent = "Demo result from a recorded run on " + String(result.recorded_at);
      demoNote.hidden = false;
    }

    (result.warnings || []).forEach(function (warning) {
      addStrip(String(warning), "strip-warning");
    });
  }

  function renderRepoFacts(result) {
    repoSource.textContent = result.source || "uploaded diff";
    var stats = result.stats || {};
    var added = Number(stats.added) || 0;
    var removed = Number(stats.removed) || 0;
    var files = Number(stats.files) || (result.files || []).length;
    repoStats.textContent = "+" + added + " / -" + removed + " · " + files + (files === 1 ? " file" : " files");
  }

  function renderRisk(result) {
    var score = Number(result.risk_score);
    if (!isFinite(score)) score = 0;
    score = Math.max(0, Math.min(100, Math.round(score)));
    var from = Number(scoreValue.textContent);
    if (!isFinite(from)) from = 0;

    scoreValue.setAttribute("aria-label", "Risk score " + score + " out of 100");
    scoreLabel.textContent = result.risk_label || (score < 30 ? "Low risk" : score < 60 ? "Medium risk" : "High risk");
    riskSection.dataset.risk = score < 30 ? "low" : score < 60 ? "medium" : "high";
    riskStatus.textContent = score < 30 ? "Low" : score < 60 ? "Medium" : "High";

    setScoreArc(0);
    if (prefersReducedMotion) {
      scoreValue.textContent = String(score);
      setScoreArc(score);
    } else {
      var started = performance.now();
      var duration = 900;
      (function tick(now) {
        var t = Math.min(1, (now - started) / duration);
        var eased = 1 - Math.pow(1 - t, 3);
        scoreValue.textContent = String(Math.round(from + (score - from) * eased));
        if (t < 1) requestAnimationFrame(tick);
        else setScoreArc(score);
      })(started);
    }

    breakdown.replaceChildren();
    (result.risk_breakdown || []).forEach(function (row) {
      var points = Number(row.points) || 0;
      var max = Number(row.max) || 0;
      var item = el("li", "breakdown-row");
      if (row.note) item.title = row.note;
      var head = el("div", "breakdown-head");
      head.append(el("span", "breakdown-factor", row.factor || ""));
      head.append(el("span", "breakdown-points", points + " / " + max));
      var track = el("div", "breakdown-track");
      var fill = el("div", "breakdown-fill");
      var pct = max > 0 ? Math.max(0, Math.min(100, (points / max) * 100)) : 0;
      fill.style.width = "0%";
      track.append(fill);
      item.append(head, track);
      breakdown.append(item);
      requestAnimationFrame(function () {
        requestAnimationFrame(function () { fill.style.width = pct.toFixed(1) + "%"; });
      });
    });
  }

  function renderFindings(findings) {
    findingsList.replaceChildren();
    findingsCount.textContent = String(findings.length);
    findingsEmpty.hidden = findings.length > 0;
    if (!findings.length) {
      findingsEmpty.textContent = "No findings reported for this change.";
      return;
    }
    sortedFindings(findings).forEach(function (finding) {
      var sev = finding.severity === "high" || finding.severity === "medium" || finding.severity === "low"
        ? finding.severity
        : "medium";
      var card = el("article", "finding-card sev-" + sev);
      var head = el("div", "finding-card-head");
      head.append(el("span", "finding-chip sev-" + sev, sev.toUpperCase()));
      head.append(el("span", "finding-card-agent", agentName(finding.agent)));
      var loc = String(finding.file || "");
      if (finding.line) loc += ":" + finding.line;
      head.append(el("span", "finding-card-loc", loc));
      card.append(head);
      card.append(el("p", "finding-card-issue", finding.issue || ""));

      var confidence = Number(finding.confidence);
      if (!isFinite(confidence)) confidence = 0;
      var foot = el("div", "finding-card-foot");
      foot.append(el("span", "", "confidence " + confidence.toFixed(2)));
      var track = el("span", "confidence-track");
      var fill = el("span", "confidence-fill");
      fill.style.width = Math.round(confidence * 100) + "%";
      track.append(fill);
      foot.append(track);
      if (finding.rechecked) foot.append(el("span", "", "re-checked"));
      card.append(foot);
      findingsList.append(card);
    });
  }

  function traceItem(event) {
    var item = el("li", "trace-item" + (event.recheck ? " recheck" : ""));
    var top = el("div", "trace-top");
    top.append(el("span", "trace-agent", event.agent || ""));
    top.append(el("span", "trace-tool", event.tool || ""));
    top.append(el("span", "trace-duration", formatMs(event.duration_ms)));
    item.append(top);
    if (event.recheck) {
      item.append(el("span", "trace-recheck-label", RECHECK_LABEL));
    } else {
      item.append(el("p", "trace-summary", event.summary || ""));
    }
    item.title = event.summary || "";
    return item;
  }

  function appendTrace(event) {
    state.agentEvents += 1;
    traceEmpty.hidden = true;
    traceList.append(traceItem(event));
    traceCount.textContent = String(traceList.children.length);
    handleAgentEvent(event);
  }

  function renderTrace(events) {
    traceList.replaceChildren();
    events.forEach(function (event) { traceList.append(traceItem(event)); });
    traceEmpty.hidden = events.length > 0;
    traceCount.textContent = String(events.length);
    resetAgentOutputs();
    events.forEach(function (event) {
      var key = agentKey(event.agent);
      if (key) addAgentEvent(key, event);
    });
  }

  function countLabel(findings) {
    var counts = { high: 0, medium: 0, low: 0 };
    findings.forEach(function (finding) {
      var sev = finding.severity;
      if (sev === "high" || sev === "medium" || sev === "low") counts[sev] += 1;
      else counts.medium += 1;
    });
    var parts = [];
    if (counts.high) parts.push(counts.high + " high");
    if (counts.medium) parts.push(counts.medium + " medium");
    if (counts.low) parts.push(counts.low + " low");
    return parts.length ? parts.join(", ") : "No findings";
  }

  function renderFiles() {
    fileList.replaceChildren();
    state.fileItems = [];
    var files = state.files;
    filesCount.textContent = String(files.length);
    filesEmpty.hidden = files.length > 0;
    if (!files.length) {
      filesEmpty.textContent = "No changed files.";
      return;
    }
    files.forEach(function (file, index) {
      var item = el("li", "file-item");
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", "false");
      item.tabIndex = -1;
      item.id = "file-option-" + index;
      item.dataset.index = String(index);
      item.append(el("span", "file-name", file.path));
      item.append(el("span", "file-count", countLabel(file.findings)));
      item.addEventListener("click", function () {
        state.focusIndex = index;
        selectFile(index);
        item.focus({ preventScroll: true });
      });
      fileList.append(item);
      state.fileItems.push(item);
    });
  }

  function selectFile(index) {
    var files = state.files;
    if (index < 0 || index >= files.length) return;
    state.selectedIndex = index;
    state.focusIndex = index;
    state.fileItems.forEach(function (item, i) {
      var selected = i === index;
      item.setAttribute("aria-selected", selected ? "true" : "false");
      item.tabIndex = selected ? 0 : -1;
    });
    renderDiff(files[index]);
  }

  function sortedFindings(findings) {
    return findings.slice().sort(function (a, b) {
      var ra = SEVERITY_RANK[a.severity] !== undefined ? SEVERITY_RANK[a.severity] : 3;
      var rb = SEVERITY_RANK[b.severity] !== undefined ? SEVERITY_RANK[b.severity] : 3;
      if (ra !== rb) return ra - rb;
      return (Number(b.confidence) || 0) - (Number(a.confidence) || 0);
    });
  }

  function findingRow(finding) {
    var sev = finding.severity === "high" || finding.severity === "medium" || finding.severity === "low"
      ? finding.severity
      : "medium";
    var row = el("div", "finding-row");
    var block = el("div", "finding sev-" + sev);
    var head = el("div", "finding-head");
    var confidence = Number(finding.confidence);
    if (!isFinite(confidence)) confidence = 0;
    head.append(el("span", "finding-sev sev-text-" + sev, sev.toUpperCase()));
    head.append(el("span", "finding-dot", "\u00b7"));
    head.append(el("span", "finding-agent", agentName(finding.agent)));
    head.append(el("span", "finding-dot", "\u00b7"));
    head.append(el("span", "finding-conf", "confidence " + confidence.toFixed(2)));
    if (confidence < 0.6) {
      head.append(el("span", "finding-dot", "\u00b7"));
      head.append(el("span", "finding-lowconf", "low confidence, re-checked"));
    }
    head.setAttribute(
      "aria-label",
      sev.toUpperCase() + ", " + agentName(finding.agent) + ", confidence " + confidence.toFixed(2) +
        (confidence < 0.6 ? ", low confidence, re-checked" : "")
    );
    block.append(head);
    block.append(el("p", "finding-issue", finding.issue || ""));
    row.append(block);
    return row;
  }

  function diffRow(line) {
    if (line.type === "hunk") {
      return el("div", "diff-row hunk", line.text || "");
    }
    var kind = line.type === "add" ? "add" : line.type === "remove" ? "remove" : "context";
    var row = el("div", "diff-row " + kind);
    row.append(el("span", "ln", line.old_line !== null && line.old_line !== undefined ? line.old_line : ""));
    row.append(el("span", "ln", line.new_line !== null && line.new_line !== undefined ? line.new_line : ""));
    row.append(el("span", "sign", kind === "add" ? "+" : kind === "remove" ? "-" : " "));
    var code = el("span", "code");
    highlightInto(code, line.text || "");
    row.append(code);
    return row;
  }

  function renderDiff(file) {
    diffView.replaceChildren();
    emptyState.hidden = true;
    diffView.hidden = false;
    diffFileName.textContent = file ? file.path : "";

    if (!file) {
      diffView.append(el("p", "diff-message", "No changed files were parsed from this diff."));
      return;
    }
    if (file.binary) {
      var reason = file.skipped_reason || "binary";
      diffView.append(el("p", "diff-message", "Skipped: " + reason + "."));
      return;
    }
    if (!file.inDiff) {
      diffView.append(el("p", "diff-message", "This file is not part of the parsed diff. Findings reported for it are shown below."));
    }

    var lines = file.lines || [];
    var container = el("div", "diff-inner");
    var findings = sortedFindings(file.findings || []);

    if (!lines.length) {
      if (!findings.length && file.inDiff) {
        diffView.append(el("p", "diff-message", "No diff lines are available for this file."));
      }
    }

    var lineIndex = {};
    var codeIndices = [];
    lines.forEach(function (line, i) {
      if (line.type !== "hunk") codeIndices.push(i);
      if (line.new_line !== null && line.new_line !== undefined) lineIndex[line.new_line] = i;
    });

    var anchored = {};
    var topFindings = [];
    findings.forEach(function (finding) {
      var anchor = -1;
      var lineNo = Number(finding.line) || 0;
      if (lineNo > 0 && lines.length) {
        if (lineIndex[lineNo] !== undefined) {
          anchor = lineIndex[lineNo];
        } else {
          var best = -1;
          var bestLine = null;
          codeIndices.forEach(function (i) {
            var nl = lines[i].new_line;
            if (nl !== null && nl !== undefined && nl >= lineNo && (bestLine === null || nl < bestLine)) {
              best = i;
              bestLine = nl;
            }
          });
          anchor = best >= 0 ? best : codeIndices[codeIndices.length - 1];
        }
      }
      if (anchor < 0) {
        topFindings.push(finding);
      } else {
        if (!anchored[anchor]) anchored[anchor] = [];
        anchored[anchor].push(finding);
      }
    });

    topFindings.forEach(function (finding) { container.append(findingRow(finding)); });
    lines.forEach(function (line, i) {
      container.append(diffRow(line));
      var here = anchored[i];
      if (here) here.forEach(function (finding) { container.append(findingRow(finding)); });
    });
    diffView.append(container);
  }

  /* ---------- interaction ---------- */

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (state.running) return;
    var url = prInput.value.trim();
    startAnalysis({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pr_url: url })
    });
  });

  uploadBtn.addEventListener("click", function () {
    if (state.running) return;
    fileInput.click();
  });

  fileInput.addEventListener("change", function () {
    var file = fileInput.files && fileInput.files[0];
    fileInput.value = "";
    if (!file || state.running) return;
    var data = new FormData();
    data.append("file", file);
    startAnalysis({ method: "POST", body: data });
  });

  demoBtn.addEventListener("click", function () {
    if (state.running) return;
    startAnalysis({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ demo: true })
    });
  });

  fileList.addEventListener("keydown", function (event) {
    var items = state.fileItems;
    if (!items.length) return;
    var count = items.length;
    var current = state.focusIndex;
    var target = null;
    if (event.key === "ArrowDown" || event.key === "ArrowRight") target = (current + 1) % count;
    else if (event.key === "ArrowUp" || event.key === "ArrowLeft") target = (current - 1 + count) % count;
    else if (event.key === "Home") target = 0;
    else if (event.key === "End") target = count - 1;
    else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      selectFile(state.focusIndex);
      return;
    } else {
      return;
    }
    event.preventDefault();
    state.focusIndex = target;
    items[target].focus();
  });

  fileList.addEventListener("focusin", function (event) {
    var item = event.target.closest ? event.target.closest(".file-item") : null;
    if (item && item.dataset.index !== undefined) {
      state.focusIndex = Number(item.dataset.index);
    }
  });

  /* ---------- ambient interactions ---------- */

  function setupReveal() {
    var nodes = Array.prototype.slice.call(document.querySelectorAll(".reveal"));
    if (!("IntersectionObserver" in window) || prefersReducedMotion) {
      nodes.forEach(function (node) { node.classList.add("is-visible"); });
      return;
    }
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      });
    }, { threshold: 0.08, rootMargin: "0px 0px -8% 0px" });
    nodes.forEach(function (node) { observer.observe(node); });
  }

  function setupScrollSpy() {
    var links = Array.prototype.slice.call(document.querySelectorAll("[data-nav]"));
    if (!links.length || !("IntersectionObserver" in window)) return;
    var targets = [];
    links.forEach(function (link) {
      var id = link.getAttribute("data-nav");
      var target = id === "report" ? $("review-report") : $(id);
      if (target) targets.push(target);
    });
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        var id = entry.target.id === "review-report" ? "report" : entry.target.id;
        links.forEach(function (link) {
          link.classList.toggle("is-active", link.getAttribute("data-nav") === id);
        });
      });
    }, { rootMargin: "-42% 0px -52% 0px", threshold: 0 });
    targets.forEach(function (target) { observer.observe(target); });
  }

  function setupParallax() {
    var hero = $("overview");
    if (!hero || prefersReducedMotion) return;
    try {
      if (!window.matchMedia("(pointer: fine)").matches) return;
    } catch (err) { return; }
    hero.addEventListener("pointermove", function (event) {
      var rect = hero.getBoundingClientRect();
      var x = (event.clientX - rect.left) / rect.width - 0.5;
      var y = (event.clientY - rect.top) / rect.height - 0.5;
      hero.style.setProperty("--px", (x * 12).toFixed(2));
      hero.style.setProperty("--py", (y * 12).toFixed(2));
      hero.style.setProperty("--rx", (x * 12).toFixed(2));
      hero.style.setProperty("--ry", (y * 12).toFixed(2));
    });
    hero.addEventListener("pointerleave", function () {
      hero.style.setProperty("--px", "0");
      hero.style.setProperty("--py", "0");
      hero.style.setProperty("--rx", "0");
      hero.style.setProperty("--ry", "0");
    });
  }

  function setupMapParallax() {
    var shell = document.querySelector(".agent-map-shell");
    if (!shell || prefersReducedMotion) return;
    try {
      if (!window.matchMedia("(pointer: fine)").matches) return;
    } catch (err) { return; }
    shell.addEventListener("pointermove", function (event) {
      var rect = shell.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      var x = (event.clientX - rect.left) / rect.width - 0.5;
      var y = (event.clientY - rect.top) / rect.height - 0.5;
      shell.style.setProperty("--map-rx", (-y * 2.4).toFixed(2) + "deg");
      shell.style.setProperty("--map-ry", (x * 3.2).toFixed(2) + "deg");
      shell.style.setProperty("--map-px", (x * 8).toFixed(1) + "px");
      shell.style.setProperty("--map-py", (y * 5).toFixed(1) + "px");
    });
    shell.addEventListener("pointerleave", function () {
      shell.style.setProperty("--map-rx", "0deg");
      shell.style.setProperty("--map-ry", "0deg");
      shell.style.setProperty("--map-px", "0px");
      shell.style.setProperty("--map-py", "0px");
    });
  }

  function setupMagneticButtons() {
    if (prefersReducedMotion) return;
    try {
      if (!window.matchMedia("(pointer: fine)").matches) return;
    } catch (err) { return; }
    Array.prototype.slice.call(document.querySelectorAll(".btn.magnetic")).forEach(function (button) {
      button.addEventListener("pointermove", function (event) {
        if (button.disabled) return;
        var rect = button.getBoundingClientRect();
        var x = ((event.clientX - rect.left) / rect.width - 0.5) * 8;
        var y = ((event.clientY - rect.top) / rect.height - 0.5) * 6;
        button.style.setProperty("--mx", x.toFixed(1) + "px");
        button.style.setProperty("--my", y.toFixed(1) + "px");
      });
      button.addEventListener("pointerleave", function () {
        button.style.setProperty("--mx", "0px");
        button.style.setProperty("--my", "0px");
      });
    });
  }

  setupReveal();
  setupScrollSpy();
  setupParallax();
  setupMapParallax();
  setupMagneticButtons();
  setControls();
})();
