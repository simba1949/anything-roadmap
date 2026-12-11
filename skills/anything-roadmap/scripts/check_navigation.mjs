import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, mkdtemp, readFile, readdir, realpath, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [htmlPath, chromePath, outputDir] = process.argv.slice(2);
if (!htmlPath || !chromePath || !outputDir || typeof WebSocket !== "function") {
  console.error("Node.js 22+: node check_navigation.mjs <formal.html> <chrome executable> <evidence directory>");
  process.exit(2);
}

const html = await realpath(htmlPath);
const sha256 = data => createHash("sha256").update(data).digest("hex");
const sourceBytes = await readFile(path.join(path.dirname(html), "04-learning-map/learning-map.md"));
const htmlHash = sha256(await readFile(html));
const page = pathToFileURL(html).href;
await mkdir(outputDir, { recursive: true });
const evidenceRoot = await realpath(outputDir);
const profile = await mkdtemp(path.join(evidenceRoot, "navigation-chrome-"));
const chromeArgs = [
  "--no-sandbox", "--no-first-run", "--no-default-browser-check",
  "--disable-extensions", "--disable-background-networking",
  "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
  "--user-data-dir=" + profile, "about:blank",
];
if (!path.basename(chromePath).toLowerCase().includes("headless")) {
  chromeArgs.unshift("--headless=new", "--disable-gpu");
}
const chrome = spawn(chromePath, chromeArgs, { stdio: "ignore", windowsHide: true });
let launchError;
chrome.on("error", error => { launchError = error; });
const browserExited = new Promise(resolve => chrome.once("exit", resolve));

async function until(probe, label) {
  const deadline = Date.now() + 6000;
  do {
    if (launchError) throw launchError;
    const result = await probe();
    if (result) return result;
    await delay(50);
  } while (Date.now() < deadline);
  throw new Error("Timeout: " + label);
}

let socket;
let closeBrowser;
const report = {
  html_sha256: htmlHash,
  source_sha256: sha256(sourceBytes),
  checked_at: new Date().toISOString(),
  viewports: [],
  remoteRequests: [],
  runtimeErrors: [],
};
try {
  const port = await until(async () => {
    try {
      return (await readFile(path.join(profile, "DevToolsActivePort"), "utf8")).match(/^\d+/)?.[0];
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
    }
  }, "Chrome DevTools");
  const targets = await (await fetch("http://127.0.0.1:" + port + "/json/list", {
    signal: AbortSignal.timeout(6000),
  })).json();
  socket = new WebSocket(targets.find(target => target.type === "page").webSocketDebuggerUrl);
  await until(() => socket.readyState === WebSocket.OPEN, "CDP connection");

  let sequence = 0;
  const pending = new Map();
  socket.addEventListener("message", event => {
    const message = JSON.parse(event.data);
    if (message.method === "Runtime.exceptionThrown") report.runtimeErrors.push(message.params.exceptionDetails);
    if (message.method === "Network.requestWillBeSent" && /^https?:/i.test(message.params.request.url)) {
      report.remoteRequests.push(message.params.request.url);
    }
    pending.get(message.id)?.(message);
  });
  async function send(method, params = {}) {
    const id = ++sequence;
    const message = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("CDP timeout: " + method)), 6000);
      pending.set(id, response => {
        clearTimeout(timer);
        resolve(response);
      });
      socket.send(JSON.stringify({ id, method, params }));
    }).finally(() => pending.delete(id));
    if (message.error) throw new Error(method + ": " + message.error.message);
    return message.result;
  }
  closeBrowser = () => socket.send(JSON.stringify({ id: ++sequence, method: "Browser.close" }));
  async function read(fn, ...args) {
    const result = await send("Runtime.evaluate", {
      expression: "(" + fn.toString() + ")(..." + JSON.stringify(args) + ")",
      returnByValue: true,
    });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
    return result.result.value;
  }
  async function click(selector, touch) {
    const point = await read(selector => {
      const target = document.querySelector(selector);
      target?.scrollIntoView({ block: "center", behavior: "instant" });
      const rect = target?.getBoundingClientRect();
      if (!rect) return null;
      const x = rect.left + rect.width / 2;
      const y = rect.top + rect.height / 2;
      return target.contains(document.elementFromPoint(x, y)) ? { x, y } : null;
    }, selector);
    assert.ok(point, "Unreachable control: " + selector);
    if (touch) {
      await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [point] });
      await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    } else {
      for (const type of ["mousePressed", "mouseReleased"]) {
        await send("Input.dispatchMouseEvent", { type, ...point, button: "left", clickCount: 1 });
      }
    }
  }
  async function key(key, code, virtualKeyCode, modifiers = 0) {
    for (const type of ["keyDown", "keyUp"]) {
      await send("Input.dispatchKeyEvent", {
        type, key, code, windowsVirtualKeyCode: virtualKeyCode,
        nativeVirtualKeyCode: virtualKeyCode, modifiers,
      });
    }
  }
  let screenshotDirectory = evidenceRoot;
  let downloadDirectory = evidenceRoot;
  async function screenshot(name) {
    const result = await send("Page.captureScreenshot", { format: "png" });
    const file = path.join(screenshotDirectory, name + ".png");
    await writeFile(file, Buffer.from(result.data, "base64"));
    return file;
  }
  async function download(button, expectedName, touch) {
    const before = new Set(await readdir(downloadDirectory));
    await click(button, touch);
    const name = await until(async () => (await readdir(downloadDirectory)).find(
      candidate => !before.has(candidate) && candidate === expectedName,
    ), "browser download " + expectedName);
    const bytes = await readFile(path.join(downloadDirectory, name));
    return { name, bytes, sha256: sha256(bytes), file: path.join(downloadDirectory, name) };
  }
  const snapshot = () => read(() => {
    const visible = selector => Boolean(document.querySelector(selector)?.checkVisibility({
      visibilityProperty: true, opacityProperty: true,
    }));
    return {
      home: visible("#overview"), workspace: visible("#content"), locationLabel: visible("#location"),
      sidebar: visible("#sidebar"), drawer: visible("#drawer-open"), search: visible("#search"),
      panels: {
        domain: visible("#domain-map"), path: visible("#learning-path"),
        dependencies: visible("#dependencies"), nodes: visible("#learning-content"),
      },
      activeNodes: [...document.querySelectorAll("main article.node[data-workspace-node]")]
        .filter(article => article.checkVisibility({ visibilityProperty: true, opacityProperty: true }))
        .map(article => article.id),
      currentViews: [...document.querySelectorAll("#sidebar-links a[aria-current]")].map(link => link.hash),
      currentNodes: [...document.querySelectorAll("[data-nav-target][aria-current], [data-nav-target].current")]
        .map(link => link.getAttribute("data-nav-target")),
      expandedModules: [...document.querySelectorAll('.module-nav-toggle[aria-expanded="true"]')]
        .map(link => link.getAttribute("data-node-id")),
      entries: [...document.querySelectorAll("#overview a[href^='#']")].map(link => link.hash),
      statsCount: [...document.querySelectorAll("#stats .stats div")].filter(item =>
        item.checkVisibility({ visibilityProperty: true, opacityProperty: true })).length,
      bottom: document.querySelector("#overview").getBoundingClientRect().bottom + scrollY,
      documentHeight: document.documentElement.scrollHeight, height: innerHeight,
      scrollWidth: document.documentElement.scrollWidth, width: innerWidth,
      focus: document.activeElement.id, hash: location.hash,
    };
  });
  async function open(url) {
    await send("Page.navigate", { url });
    await until(() => read(url => location.href === url && Boolean(window.__roadmapSearch), url), "page initialization");
  }
  function assertViewport(state, width, height) {
    assert.equal(state.width, width, "Browser layout width differs from the requested viewport");
    assert.equal(state.height, height, "Browser layout height differs from the requested viewport");
    assert.ok(state.scrollWidth <= width + 1, "Page has horizontal overflow");
  }
  function assertHome(state) {
    assert.ok(state.home && !state.workspace && !state.sidebar && !state.drawer && !state.search && !state.locationLabel,
      "Study controls or content are visible on the homepage");
    assert.deepEqual(state.entries, ["#domain-map"]);
    assert.ok(state.statsCount >= 5, "Homepage statistics are incomplete");
    assert.ok(state.bottom >= state.height - 1 && Math.abs(state.documentHeight - state.bottom) <= 1, "Homepage must fill the viewport on its own");
    assert.ok(state.scrollWidth <= state.width + 1, "Homepage has horizontal overflow");
  }
  function assertPanel(state, active) {
    for (const panel of ["domain", "path", "dependencies", "nodes"]) {
      assert.equal(state.panels[panel], panel === active, panel + " panel visibility is incorrect");
    }
  }

  await send("Runtime.enable");
  await send("Network.enable");
  await send("Page.enable");
  report.browser = (await send("Browser.getVersion")).product;
  for (const [width, height, scale = 100] of [[1440, 900], [1024, 768], [390, 844], [320, 720], [390, 844, 150]]) {
    const label = width + "x" + height + "-" + scale;
    screenshotDirectory = path.join(evidenceRoot, "screenshots", label);
    downloadDirectory = path.join(evidenceRoot, "downloads", label);
    await mkdir(screenshotDirectory, { recursive: true });
    await mkdir(downloadDirectory, { recursive: true });
    await send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: downloadDirectory });
    const touch = width < 640;
    await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: touch });
    await send("Emulation.setTouchEmulationEnabled", { enabled: touch });
    const url = page + "?navigation-check=" + label;
    await open(url);
    await read(scale => { document.documentElement.style.fontSize = scale + "%"; }, scale);
    const result = { width, height, scale };
    report.viewports.push(result);
    try {
      result.home = await snapshot();
      assertViewport(result.home, width, height);
      assertHome(result.home);
      result.defaultTheme = await read(() => ({
        theme: document.documentElement.getAttribute("data-theme"),
        label: document.querySelector("#theme-toggle")?.textContent?.trim(),
      }));
      assert.deepEqual(result.defaultTheme, { theme: "dark", label: "浅色主题" },
        "Page must default to dark theme with light-theme toggle label");
      await screenshot("home");
      await click(".hero-action", touch);
      result.study = await snapshot();
      assertViewport(result.study, width, height);
      assert.ok(!result.study.home && result.study.workspace && result.study.search && result.study.locationLabel,
        "Study workspace or navigation controls are missing");
      assert.equal(result.study.hash, "#domain-map");
      assert.equal(result.study.focus, "domain-map");
      assertPanel(result.study, "domain");
      assert.deepEqual(result.study.activeNodes, []);
      assert.deepEqual(result.study.currentViews, ["#domain-map"]);
      assert.deepEqual(result.study.currentNodes, []);
      assert.deepEqual(result.study.expandedModules, []);
      assert.equal(Number(result.study.sidebar) + Number(result.study.drawer), 1);
      await screenshot("domain");
      assert.deepEqual(await read(() => [...document.querySelectorAll("#sidebar-links a")].map(link => link.hash)), [
        "#domain-map", "#learning-path", "#dependencies",
      ]);
      await read(() => history.back());
      result.history_home = await until(async () => {
        const state = await snapshot();
        return !state.hash && state.home && state;
      }, "back to homepage");
      assertHome(result.history_home);
      assert.equal(result.history_home.focus, "overview");
      await read(() => history.forward());
      result.history_study = await until(async () => {
        const state = await snapshot();
        return state.hash === "#domain-map" && state.workspace && state.focus === "domain-map" && state;
      }, "forward to workspace");
      await click(".brand", touch);
      result.returned_home = await snapshot();
      assertHome(result.returned_home);
      assert.equal(result.returned_home.hash, "#overview");
      assert.equal(result.returned_home.focus, "overview");
      result.home_transition = "PASS";
    } catch (error) {
      result.home_transition = "FAIL";
      result.home_error = error.message;
    }

    try {
      await open(url + "#domain-map");
      await read(scale => { document.documentElement.style.fontSize = scale + "%"; }, scale);
      const study = await snapshot();
      assertViewport(study, width, height);
      assertPanel(study, "domain");
      result.roster = await read(() => {
        const articles = [...document.querySelectorAll("main article.node[data-node-id]")];
        const path = [...document.querySelectorAll("#learning-path-list a")];
        const edges = [...document.querySelectorAll("#dependencies li[data-source]")];
        const order = path.map(link => link.hash.slice(6));
        return {
          articles: articles.length,
          modules: articles.filter(article => article.dataset.nodeType === "module").length,
          topics: articles.filter(article => article.dataset.nodeType === "topic").length,
          moduleRows: document.querySelectorAll(".module-nav-toggle").length,
          topicRows: [...document.querySelectorAll("#topics a[data-nav-target]")].filter(link =>
            document.getElementById(link.hash.slice(1))?.dataset.nodeType === "topic").length,
          pathCount: path.length,
          pathDeclared: Number(document.getElementById("learning-path-list")?.dataset.nodeCount || 0),
          pathOrder: order,
          dependencies: edges.length,
          topology: edges.every(edge =>
            order.indexOf(edge.dataset.target) >= 0 && order.indexOf(edge.dataset.target) < order.indexOf(edge.dataset.source)),
        };
      });
      assert.equal(result.roster.moduleRows, result.roster.modules, "Module rows differ from approved modules");
      assert.equal(result.roster.topicRows, result.roster.topics, "Topic rows differ from approved topics");
      assert.equal(result.roster.pathCount, result.roster.articles, "Learning path does not cover every node");
      assert.equal(result.roster.pathDeclared, result.roster.articles, "Learning path count declaration is wrong");
      assert.equal(result.roster.topology, true, "Learning path violates prerequisites");
      const drawerNeeded = study.drawer;
      const clickSidebar = async hash => {
        if (drawerNeeded) await click("#drawer-open", touch);
        await click("#sidebar-links a[href='" + hash + "']", touch);
      };
      try {
        const pathControl = await read(() => {
          const link = document.querySelector("#sidebar-links a[href='#learning-path']");
          return {
            expanded: link.getAttribute("aria-expanded"), popup: link.getAttribute("aria-haspopup"),
            nestedPath: Boolean(document.querySelector("#sidebar-links #learning-path-list, #sidebar-links ul, #sidebar-links ol, #sidebar-links details")),
          };
        });
        assert.deepEqual(pathControl, { expanded: null, popup: null, nestedPath: false });
        await clickSidebar("#learning-path");
        result.path = await snapshot();
        assertViewport(result.path, width, height);
        assertPanel(result.path, "path");
        assert.equal(result.path.hash, "#learning-path");
        assert.equal(result.path.focus, "learning-path");
        assert.deepEqual(result.path.activeNodes, []);
        assert.deepEqual(result.path.currentViews, ["#learning-path"]);
        assert.deepEqual(result.path.currentNodes, []);
        assert.deepEqual(result.path.expandedModules, []);
        await screenshot("learning-path");
        await clickSidebar("#dependencies");
        result.dependencies = await snapshot();
        assertViewport(result.dependencies, width, height);
        assertPanel(result.dependencies, "dependencies");
        assert.equal(result.dependencies.hash, "#dependencies");
        assert.equal(result.dependencies.focus, "dependencies");
        assert.deepEqual(result.dependencies.activeNodes, []);
        assert.deepEqual(result.dependencies.currentViews, ["#dependencies"]);
        assert.deepEqual(result.dependencies.currentNodes, []);
        assert.deepEqual(result.dependencies.expandedModules, []);
        await screenshot("dependencies");
        await clickSidebar("#domain-map");
        result.domain = await snapshot();
        assertPanel(result.domain, "domain");
        assert.equal(result.domain.hash, "#domain-map");
        assert.equal(result.domain.focus, "domain-map");
        assert.deepEqual(result.domain.activeNodes, []);
        assert.deepEqual(result.domain.currentViews, ["#domain-map"]);
        assert.deepEqual(result.domain.currentNodes, []);
        assert.deepEqual(result.domain.expandedModules, []);
        result.panel_switching = "PASS";
      } catch (error) {
        result.panel_switching = "FAIL";
        result.panel_error = error.message;
      }
      if (drawerNeeded) await click("#drawer-open", touch);
      const directory = await read(() => {
        const rows = [...document.querySelectorAll(".module-nav-toggle")];
        const longest = rows.reduce((longest, row, index) => {
          const length = row.lastElementChild?.textContent.trim().length ?? 0;
          return length > longest.length ? { index, length } : longest;
        }, { index: -1, length: 0 });
        return {
          expected: document.querySelectorAll('main article[data-node-type="module"]').length,
          rows: rows.length, index: longest.index,
        };
      });
      assert.equal(directory.rows, directory.expected, "Module directory count differs from the workspace");
      if (directory.expected === 0) {
        result.module_layout = "NOT_APPLICABLE";
      }
      if (directory.expected > 0) {
        assert.ok(directory.index >= 0, "Module titles are missing");
        const selector = ".module-nav > li:nth-child(" + (directory.index + 1) + ") > .module-nav-toggle";
        const measure = () => read(selector => {
        const row = document.querySelector(selector);
        const bounds = row.getBoundingClientRect();
        const [code, title] = row.children;
        const target = document.getElementById(row.hash.slice(1));
        const relative = element => {
          const rect = element.getBoundingClientRect();
          return { left: rect.left - bounds.left, width: rect.width };
        };
        return {
          hash: row.hash, title: title.textContent.trim(), width: bounds.width, label: relative(title),
          targetTitle: target?.querySelector(".node-header h2")?.textContent.trim(),
          code: relative(code), expanded: row.getAttribute("aria-expanded"),
          current: row.getAttribute("aria-current"), symbol: getComputedStyle(row, "::after").content,
        };
        }, selector);
        result.before = await measure();
        await click(selector, touch);
        const moduleState = await snapshot();
        assertPanel(moduleState, "nodes");
        assert.deepEqual(moduleState.activeNodes, [result.before.hash.slice(1)]);
        assert.equal(moduleState.currentViews.length, 0);
        if (drawerNeeded) await click("#drawer-open", touch);
        result.after = await measure();
        const { before, after } = result;
        assert.equal((await snapshot()).hash, before.hash);
        assert.equal(after.title, before.title);
        assert.equal(after.title, after.targetTitle, "Directory title differs from the destination heading");
        assert.equal(after.expanded, "true");
        assert.equal(after.current, "location");
        assert.notEqual(after.symbol, before.symbol, "Expand symbol did not change");
        assert.ok(after.label.width > 0 && after.label.left >= after.code.left + after.code.width,
          "Title overlaps the module ID or has no visible column");
        assert.ok(Math.abs(after.label.left - before.label.left) <= 1, "Title moved to another column");
        assert.ok(Math.abs(after.code.left - before.code.left) <= 1, "Module ID moved to another column");
        assert.ok(Math.abs((after.label.width - before.label.width) - (after.width - before.width)) <= 1, "Title column collapsed");
        await screenshot("module");
        const firstChild = await read(anchor => {
          const link = document.querySelector("#nav-children-" + anchor + " a[data-nav-target]");
          return link ? { hash: link.hash, target: link.getAttribute("data-nav-target") } : null;
        }, before.hash.slice(1));
        if (firstChild) {
          const childSelector = "#nav-children-" + before.hash.slice(1) + " a[data-nav-target='" + firstChild.target + "']";
          await click(childSelector, touch);
          const childState = await snapshot();
          assertPanel(childState, "nodes");
          assert.deepEqual(childState.activeNodes, [firstChild.hash.slice(1)]);
          assert.equal(childState.hash, firstChild.hash);
          assert.equal(childState.currentViews.length, 0);
          if (drawerNeeded) await click("#drawer-open", touch);
          await click(selector, touch);
          const backToModule = await snapshot();
          assertPanel(backToModule, "nodes");
          assert.deepEqual(backToModule.activeNodes, [before.hash.slice(1)]);
          assert.equal(backToModule.hash, before.hash);
          if (drawerNeeded) await click("#drawer-open", touch);
        }
        await click(selector, touch);
        assert.equal((await measure()).expanded, "false");
        if (drawerNeeded && await read(() => Boolean(document.querySelector("#directory-dialog")?.open))) {
          await click("#drawer-close", touch);
        }
        await clickSidebar("#learning-path");
        const backToPath = await snapshot();
        assertPanel(backToPath, "path");
        assert.deepEqual(backToPath.activeNodes, []);
        assert.deepEqual(backToPath.currentViews, ["#learning-path"]);
        assert.deepEqual(backToPath.currentNodes, []);
        assert.deepEqual(backToPath.expandedModules, []);
        await clickSidebar("#domain-map");
        const backToDomain = await snapshot();
        assertPanel(backToDomain, "domain");
        assert.deepEqual(backToDomain.activeNodes, []);
        assert.deepEqual(backToDomain.currentViews, ["#domain-map"]);
        assert.deepEqual(backToDomain.currentNodes, []);
        assert.deepEqual(backToDomain.expandedModules, []);
        if (drawerNeeded) await click("#drawer-open", touch);
        await click(selector, touch);
        const reopenModule = await snapshot();
        assertPanel(reopenModule, "nodes");
        assert.deepEqual(reopenModule.activeNodes, [before.hash.slice(1)]);
        assert.equal(reopenModule.hash, before.hash);
        result.module_layout = "PASS";
      }
    } catch (error) {
      result.module_layout = "FAIL";
      result.module_error = error.message;
    }

    try {
      if (await read(() => Boolean(document.querySelector("#directory-dialog")?.open))) {
        await click("#drawer-close", touch);
        await until(() => read(() =>
          !document.querySelector("#directory-dialog").open &&
          document.activeElement.id === "drawer-open"), "directory close before search");
      }
      const nodeId = await read(() => {
        const point = document.querySelector('main article[data-node-type="knowledge_point"]');
        return (point || document.querySelector("main article.node[data-workspace-node]"))?.dataset.nodeId;
      });
      assert.ok(nodeId, "No approved node is available for interaction");

      await read(() => document.querySelector("#search-input").focus());
      await until(() => read(() => document.activeElement.id === "search-input"), "search focus");
      await send("Input.insertText", { text: nodeId });
      await until(() => read(nodeId => {
        const results = document.querySelector("#search-results");
        return results && !results.hidden &&
          Boolean(results.querySelector("a[data-jump-node-id='" + nodeId + "']"));
      }, nodeId), "search result");
      result.search = await read(() => ({
        query: document.querySelector("#search-input").value,
        count: document.querySelector("#search-count").textContent,
        visible: !document.querySelector("#search-results").hidden,
      }));
      await click("#search-results a[data-jump-node-id='" + nodeId + "']", touch);
      result.searchState = await snapshot();
      assertPanel(result.searchState, "nodes");
      assert.deepEqual(result.searchState.activeNodes, ["node-" + nodeId]);
      assert.equal(result.searchState.hash, "#node-" + nodeId);
      await screenshot("search-result");

      const detailSelector = "#node-" + nodeId + " .node-detail";
      await click(detailSelector, touch);
      await until(() => read(() => document.querySelector("#node-dialog").open &&
        document.activeElement.id === "node-dialog-close"), "detail dialog");
      await screenshot("detail");
      await key("Escape", "Escape", 27);
      await until(() => read(detailSelector => !document.querySelector("#node-dialog").open &&
        document.activeElement.matches(detailSelector), detailSelector), "detail focus restore");

      await click("#export-open", touch);
      await until(() => read(() => document.querySelector("#export-dialog").open), "export dialog");
      const expectedName = await read(() => document.querySelector("#export-filename").textContent);
      const exported = await download("#export-markdown", expectedName, touch);
      assert.deepEqual(exported.bytes, sourceBytes, "H11 browser download differs from approved Markdown");
      result.download = {
        name: exported.name,
        bytes: exported.bytes.length,
        sha256: exported.sha256,
        exact: true,
      };
      await click("#export-close", touch);
      await until(() => read(() => !document.querySelector("#export-dialog").open &&
        document.activeElement.id === "export-open"), "export focus restore");

      await delay(150);
      await read(() => document.querySelector("#search-input").focus());
      await until(() => read(() => document.activeElement.id === "search-input"), "search focus after export");
      await read(() => document.querySelector("#search-input").dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })));
      await until(() => read(() => document.querySelector("#search-input").value === "" &&
        document.querySelector("#search-results").hidden), "search Escape clear");
      assert.equal(await read(() => document.querySelector("#search-input").value), "");
      assert.equal(await read(() => document.querySelector("#search-results").hidden), true);
      await click("#theme-toggle", touch);
      const lightTheme = await read(() => ({
        theme: document.documentElement.getAttribute("data-theme"),
        label: document.querySelector("#theme-toggle")?.textContent?.trim(),
      }));
      assert.deepEqual(lightTheme, { theme: "light", label: "深色主题" }, "Theme toggle did not switch to light");
      await click("#theme-toggle", touch);
      const darkTheme = await read(() => ({
        theme: document.documentElement.getAttribute("data-theme"),
        label: document.querySelector("#theme-toggle")?.textContent?.trim(),
      }));
      assert.deepEqual(darkTheme, { theme: "dark", label: "浅色主题" }, "Theme toggle did not restore dark");
      result.themeToggle = "PASS";
      result.interaction = "PASS";
    } catch (error) {
      result.interaction = "FAIL";
      result.interaction_error = error.message;
    }
  }
  assert.equal(sha256(await readFile(html)), htmlHash, "HTML changed during the browser run");
  const sessionOk = report.viewports.every(result =>
    result.home_transition === "PASS" && result.panel_switching === "PASS" &&
    ["PASS", "NOT_APPLICABLE"].includes(result.module_layout) && result.interaction === "PASS");
  report.features = {
    H01: report.viewports.every(result => result.home_transition === "PASS") ? "PASS" : "FAIL",
    H02: report.viewports.every(result => result.home?.statsCount >= 5) ? "PASS" : "FAIL",
    H03: report.viewports.every(result => ["PASS", "NOT_APPLICABLE"].includes(result.module_layout)) ? "PASS" : "FAIL",
    H04: report.viewports.every(result => result.roster && result.roster.topicRows === result.roster.topics) ? "PASS" : "FAIL",
    H05: report.viewports.every(result => result.interaction === "PASS") ? "PASS" : "FAIL",
    H06: report.viewports.every(result => result.interaction === "PASS" && result.search?.visible) ? "PASS" : "FAIL",
    H07: report.viewports.every(result => result.interaction === "PASS" && result.searchState?.activeNodes.length === 1) ? "PASS" : "FAIL",
    H08: report.viewports.every(result => result.panel_switching === "PASS" &&
      result.roster?.pathCount === result.roster?.articles) ? "PASS" : "FAIL",
    H09: report.viewports.every(result => result.panel_switching === "PASS" && result.roster) ? "PASS" : "FAIL",
    H10: report.viewports.length === 5 && sessionOk ? "PASS" : "FAIL",
    H11: report.viewports.every(result => result.download?.exact) ? "PASS" : "FAIL",
  };
  report.ok = sessionOk &&
    Object.values(report.features).every(value => value === "PASS") &&
    report.remoteRequests.length === 0 && report.runtimeErrors.length === 0;
} catch (error) {
  report.ok = false;
  report.error = error.message;
} finally {
  if (socket?.readyState === WebSocket.OPEN && closeBrowser) {
    closeBrowser();
    await Promise.race([browserExited, delay(1000)]);
  }
  socket?.close();
  if (chrome.exitCode === null) chrome.kill();
  await Promise.race([browserExited, delay(750)]);
  try {
    const resolvedProfile = await realpath(profile);
    if (path.dirname(resolvedProfile) === evidenceRoot && resolvedProfile === profile) {
      await rm(resolvedProfile, { recursive: true, force: true, maxRetries: 4, retryDelay: 150 });
    }
  } catch (error) {
    if (error.code !== "ENOENT") console.error(error.message);
  }
}
console.log(JSON.stringify(report, null, 2));
process.exitCode = report.ok ? 0 : 1;
