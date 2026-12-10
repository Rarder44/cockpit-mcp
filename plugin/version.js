/*
 * The installed version and the GitHub repo to check for updates against.
 *
 * Both constants are injected by tools/generate_install.sh (-V / -R) at release time, so the
 * repository itself always carries "dev" and an empty repo: a dev copy never offers an update.
 */
var VERSION = "dev";
var UPDATE_REPO = "";