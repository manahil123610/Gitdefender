/* Gitdefender frontend: no frameworks, no external libraries. */
(function () {
  "use strict";

  var form = document.getElementById("analyze-form");
  var prInput = document.getElementById("pr-url");
  var analyzeBtn = document.getElementById("analyze-btn");
  var uploadBtn = document.getElementById("upload-btn");
  var fileInput = document.getElementById("diff-file");
  var demoBtn = document.getElementById("demo-btn");
  var statusRegion = document.getElementById("status-region");
  var demoNote = document.getElementById("demo-note");
  var fileList = document.getElementById("file-list");
  var filesEmpty = document.getElementById("files-empty");
  var diffView = document.getElementById("diff-view");
  var diffFileName = document.getElementById("diff-file-name");
  var emptyState = document.getElementById("empty-state");
  var scoreValue = document.getElementById("score-value");
  var scoreLabel = document.getElementById("score-label");
  var breakdown = document.getElementById("breakdown");
  var traceList = document.getElementById("trace-list");
  var traceEmpty = document.getElementById("trace-empty");
  var downloadReport = document.getElementById("download-report");
  var fullReport = document.getElementById("full-report");
  var fullReportText = document.getElementById("full-report-text");

  var SEVERITY_RANK = { high: 0, medium: 1, low: 2 };
  var AGENT_NAMES = {
    repo: "Repo agent",
    "repo agent": "Repo agent",
    "repository agent": "Repository agent",
    review: "Review agent",
    "review agent": "Review agent",
    security: "Security agent",
    "security agent": "Security agent",
    testing: "Testing agent",
    "testing agent": "Testing agent",
    risk: "Risk agent",
    "risk agent": "Risk agent",
    report: "Report agent",
    "report agent": "Report agent",
    "reporting agent": "Reporting agent"
  };
  var RECHECK_LABEL = "re-check 1: low-confidence finding returned to Security agent";

  var state = {
    running: false,
    finished: false,
    source: null,
    reportUrl: null,
    progressStrip: null,
    result: null,
    files: [],
    fileItems: [],
    selectedIndex: -1,
    focusIndex: 0
  };

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function agentName(agent) {
    var raw = String(agent || "").trim();
    var key = raw.toLowerCase();
    if (AGENT_NAMES[key]) return AGENT_NAMES[key];
    if (!key) return "Agent";
    return raw;
  }

  function formatMs(value) {
    var ms = Number(value);
    if (!isFinite(ms) || ms < 0) ms = 0;
    return Math.round(ms) + " ms";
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
    analyzeBtn.textContent = state.running ? "Analyzing\u2026" : "Analyze";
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

  function resetForRun() {
    closeSource();
    state.finished = false;
    state.result = null;
    state.files = [];
    state.fileItems = [];
    state.selectedIndex = -1;
    state.focusIndex = 0;
    clearStrips();
    demoNote.hidden = true;
    demoNote.textContent = "";

    scoreValue.textContent = "\u2014";
    scoreValue.setAttribute("aria-label", "Risk score not available yet");
    scoreLabel.textContent = "No analysis yet";
    breakdown.replaceChildren();

    traceList.replaceChildren();
    traceEmpty.hidden = false;

    if (state.reportUrl) {
      URL.revokeObjectURL(state.reportUrl);
      state.reportUrl = null;
    }
    downloadReport.hidden = true;
    downloadReport.removeAttribute("href");
    downloadReport.removeAttribute("download");
    fullReport.hidden = true;
    fullReport.open = false;
    fullReportText.textContent = "";

    fileList.replaceChildren();
    filesEmpty.textContent = "No files yet.";
    filesEmpty.hidden = false;
    diffView.replaceChildren();
    diffView.hidden = true;
    diffFileName.textContent = "";
    emptyState.hidden = false;
  }

  function endRun() {
    if (state.progressStrip) {
      state.progressStrip.remove();
      state.progressStrip = null;
    }
    state.running = false;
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
    setControls();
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

  /* ---------- rendering ---------- */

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
    } else {
      downloadReport.hidden = true;
      downloadReport.removeAttribute("href");
      downloadReport.removeAttribute("download");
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

  function renderRisk(result) {
    var score = Number(result.risk_score);
    if (!isFinite(score)) score = 0;
    score = Math.max(0, Math.min(100, Math.round(score)));
    scoreValue.textContent = String(score);
    scoreValue.setAttribute("aria-label", "Risk score " + score + " out of 100");
    scoreLabel.textContent = result.risk_label || (score < 30 ? "Low" : score < 60 ? "Medium" : "High risk");

    breakdown.replaceChildren();
    (result.risk_breakdown || []).forEach(function (row) {
      var points = Number(row.points) || 0;
      var max = Number(row.max) || 0;
      var item = el("li", "breakdown-row");
      var head = el("div", "breakdown-head");
      head.append(el("span", "breakdown-factor", row.factor || ""));
      head.append(el("span", "breakdown-points", points + " / " + max));
      var track = el("div", "breakdown-track");
      var fill = el("div", "breakdown-fill");
      var pct = max > 0 ? Math.max(0, Math.min(100, (points / max) * 100)) : 0;
      fill.style.width = pct.toFixed(1) + "%";
      track.append(fill);
      item.append(head, track);
      breakdown.append(item);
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
    traceEmpty.hidden = true;
    traceList.append(traceItem(event));
  }

  function renderTrace(events) {
    traceList.replaceChildren();
    events.forEach(function (event) { traceList.append(traceItem(event)); });
    traceEmpty.hidden = events.length > 0;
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
      var hunk = el("div", "diff-row hunk", line.text || "");
      return hunk;
    }
    var kind = line.type === "add" ? "add" : line.type === "remove" ? "remove" : "context";
    var row = el("div", "diff-row " + kind);
    row.append(el("span", "ln", line.old_line !== null && line.old_line !== undefined ? line.old_line : ""));
    row.append(el("span", "ln", line.new_line !== null && line.new_line !== undefined ? line.new_line : ""));
    row.append(el("span", "sign", kind === "add" ? "+" : kind === "remove" ? "-" : " "));
    row.append(el("span", "code", line.text || ""));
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

  /* ---------- events ---------- */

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

  setControls();
})();
