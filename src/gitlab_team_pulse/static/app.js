// GitLab Team Pulse browser app: routing, polling of the local backend, theme and wiring.
// The browser never talks to GitLab; it only asks this server whether cached data changed.

import { AboutDialog } from "./js/about.js";
import { api } from "./js/api.js";
import { DashboardView } from "./js/dashboard.js";
import { MeetingDialog } from "./js/meeting.js";
import { Diagnostics } from "./js/diagnostics.js";
import { PeopleView } from "./js/people.js";
import { renderStatusbar } from "./js/statusbar.js";
import { TeamsView } from "./js/teams.js";
import { tickRelativeTimes, toast } from "./js/ui.js";

const FAST_POLL_MS = 2000;
// While a refresh runs, every sync step bumps data_version; reload the (large) dashboard at most
// this often meanwhile. The final state loads as soon as the refresh ends.
const BUSY_RELOAD_MS = 10000;
const VIEWS = ["dashboard", "teams", "people"];
const TITLES = { dashboard: "Dashboard", teams: "Teams", people: "People" };

class App {
  constructor() {
    this.status = null;
    this.users = null;
    this.dashboard = null;
    this.teams = null;
    this.loadedVersion = { users: -1, dashboard: -1 };
    this.dataVersion = null;
    this.usersVersion = null;
    this.teamsVersion = null;
    this.offline = false;
    this.view = null;
    this.pollTimer = null;
    this.polling = false; // a poll is in flight
    this.pollAgain = false; // another poll was asked for meanwhile
    this.lastDashboardLoad = 0;
    this.peopleView = new PeopleView(document.getElementById("view-people"), this);
    this.dashboardView = new DashboardView(document.getElementById("view-dashboard"), this);
    this.teamsView = new TeamsView(document.getElementById("view-teams"), this);
    this.diagnostics = new Diagnostics(this);
    this.about = new AboutDialog();
    this.meeting = new MeetingDialog(this);
  }

  start() {
    for (const tab of document.querySelectorAll(".tab")) {
      tab.addEventListener("click", () => this.navigate(tab.dataset.view));
    }
    this.setupTheme();
    window.addEventListener("hashchange", () => this.route());
    document.addEventListener("keydown", (event) => {
      const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName);
      if (event.key === "/" && !typing && !event.ctrlKey && !event.metaKey) {
        event.preventDefault();
        this.navigate("people");
        this.peopleView.focusFilter();
      }
    });
    setInterval(() => tickRelativeTimes(), 1000);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) return;
      tickRelativeTimes();
      this.pollSoon();
    });
    // Start the first view's data and the teams together with the first status request
    // instead of one after the other; a failed early fetch is simply repeated later.
    const requested = this.requestedView();
    this.prefetched = new Map([["teams", api.teams().catch(() => null)]]);
    if (requested === "people") this.prefetched.set("users", api.users().catch(() => null));
    else if (requested !== "teams") this.prefetched.set("dashboard", api.dashboard().catch(() => null));
    this.poll().then(() => {
      this.route(); // takes the early fetch it needs synchronously
      this.prefetched = null; // any other early fetch would be stale by the time it is used
    });
  }

  requestedView() {
    const requested = window.location.hash.replace(/^#\/?/, "");
    return VIEWS.includes(requested) ? requested : null;
  }

  /** The early fetch for ``key`` if there is one (used once), else a fresh request. */
  async take(key, load) {
    const early = this.prefetched?.get(key);
    this.prefetched?.delete(key);
    return (early && (await early)) || load();
  }

  setupTheme() {
    const toggle = document.getElementById("theme-toggle");
    const apply = (theme) => {
      document.documentElement.setAttribute("data-theme", theme);
      toggle.setAttribute("aria-pressed", String(theme === "dark"));
      toggle.title = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
    };
    apply(document.documentElement.getAttribute("data-theme") || "light");
    toggle.addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      apply(next);
      try { sessionStorage.setItem("teampulse-theme", next); } catch { /* storage may be disabled */ }
    });
  }

  route() {
    let view = this.requestedView();
    if (!view) view = this.status && this.status.users.selected === 0 ? "people" : "dashboard";
    this.show(view);
  }

  navigate(view) {
    if (window.location.hash !== `#/${view}`) window.location.hash = `#/${view}`;
    else this.show(view);
  }

  async show(view) {
    this.view = view;
    for (const name of VIEWS) {
      document.getElementById(`view-${name}`).hidden = name !== view;
      const tab = document.getElementById(`tab-${name}`);
      if (name === view) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    }
    document.title = `${TITLES[view]} · GitLab Team Pulse`;
    // After a selection change the cached dashboard shows the previous people: show the loading
    // state instead until the fresh payload arrives, never the outdated selection.
    const outdated = view === "dashboard" && this.loadedVersion.dashboard === -1 ? this.dashboard : null;
    if (outdated) this.dashboard = null;
    this.renderView();
    await this.loadViewData();
    if (outdated && !this.dashboard) {
      // The reload failed: the last known data beats an endless skeleton (the next poll retries).
      this.dashboard = outdated;
      if (this.view === "dashboard") this.renderView();
    }
  }

  renderView() {
    if (this.view === "people") this.peopleView.render();
    else if (this.view === "teams") this.teamsView.render();
    else if (this.view === "dashboard") this.dashboardView.render();
  }

  async reloadTeams() {
    try {
      this.teams = await this.take("teams", api.teams);
      this.teamsVersion = this.teams.teams_version;
      this.renderChrome();
      if (this.view === "teams" || this.view === "dashboard") this.renderView();
    } catch (error) {
      toast(`Could not load teams: ${error.message}`, "error");
    }
  }

  async loadViewData(force = false) {
    if (this.view === "teams") {
      if (force || !this.teams) await this.reloadTeams();
      else this.teamsView.onData();
      return;
    }
    const key = this.view === "people" ? "users" : "dashboard";
    const version = key === "users" ? this.usersVersion : this.dataVersion;
    if (!force && this.loadedVersion[key] === version && this[key]) return;
    try {
      const payload = await this.take(key, key === "users" ? api.users : api.dashboard);
      this[key] = payload;
      if (key === "dashboard") this.lastDashboardLoad = Date.now();
      // The payload's own version: an early fetch may be older than the latest status.
      this.loadedVersion[key] = (key === "users" ? payload.users_version : payload.data_version) ?? version;
      this.renderView();
      if (!force && this.loadedVersion[key] !== version) await this.loadViewData(true);
    } catch (error) {
      toast(`Could not load ${key}: ${error.message}`, "error");
    }
  }

  async poll() {
    clearTimeout(this.pollTimer);
    if (this.polling) {
      this.pollAgain = true; // never two polls at once: run again right after this one
      return;
    }
    this.polling = true;
    let next = 20000;
    try {
      const status = await api.status();
      const wasOffline = this.offline;
      this.offline = false;
      this.status = status;
      next = (status.ui_poll_interval_seconds || 20) * 1000;
      const busy = status.crawler.state === "refreshing" || status.crawler.refresh_pending || this.dashboardView.refreshing;
      if (busy) next = FAST_POLL_MS;
      // Each view reloads only when its own version moves: the directory changes hourly, the
      // dashboard data on every sync step.
      const changed = this.view === "people"
        ? this.usersVersion !== status.users_version
        : this.dataVersion !== status.data_version;
      const anyChange = changed || this.dataVersion !== status.data_version;
      const teamsChanged = this.teamsVersion !== status.teams_version;
      this.dataVersion = status.data_version;
      this.usersVersion = status.users_version;
      if (teamsChanged) await this.reloadTeams();
      else if (this.view === "teams" && changed) this.teamsView.onData();
      this.renderChrome();
      this.dashboardView.onStatus(status);
      // Before the first route() there is no view yet; show() loads the right data itself.
      const crawling = status.crawler.state === "refreshing";
      // A reset version (selection changed) always loads at once.
      const throttled = crawling && this.view === "dashboard" && !wasOffline
        && this.loadedVersion.dashboard !== -1
        && Date.now() - this.lastDashboardLoad < BUSY_RELOAD_MS;
      // loadViewData() only fetches when the view's version moved, so a version seen while
      // throttled is still loaded by the first poll after the refresh.
      if (this.view && this.view !== "teams" && !throttled) await this.loadViewData();
      if (anyChange && this.diagnostics.isOpen) this.diagnostics.load();
      if (!changed && this.view === "dashboard") this.dashboardView.updateRefreshButton();
    } catch {
      this.offline = true;
      next = 5000;
      renderStatusbar(this);
    } finally {
      this.polling = false;
    }
    if (this.pollAgain) {
      this.pollAgain = false;
      next = 0;
    }
    this.pollTimer = setTimeout(() => this.poll(), next);
  }

  pollSoon() {
    clearTimeout(this.pollTimer);
    this.pollTimer = setTimeout(() => this.poll(), 300);
  }

  renderChrome() {
    renderStatusbar(this);
    const peopleCount = document.getElementById("tab-people-count");
    peopleCount.hidden = this.status.users.selected === 0;
    peopleCount.textContent = String(this.status.users.selected);
    const teamsCount = document.getElementById("tab-teams-count");
    const teams = this.teams?.teams?.length || 0;
    teamsCount.hidden = teams === 0;
    teamsCount.textContent = String(teams);
    if (this.view === "dashboard" && this.dashboard) {
      // Keep the header freshness pill current without refetching the whole dashboard.
      this.dashboard.status = this.status;
    }
  }

  onSelectionChanged() {
    this.loadedVersion.dashboard = -1;
    this.pollSoon();
  }

  openDiagnostics() {
    this.diagnostics.open();
  }
}

window.teamPulse = new App();
window.teamPulse.start();
