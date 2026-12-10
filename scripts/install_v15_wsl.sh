#!/usr/bin/env bash
# HMIS on Frappe v15 under WSL (Ubuntu 22.04 or 24.04), bench 5.x.
#
#   bash install_v15_wsl.sh                 # everything: system packages, bench, apps, site
#   SKIP_SYSTEM=1 bash install_v15_wsl.sh   # bench already works: only apps and site
#
# Settings (environment variables, all optional):
#   BENCH_DIR      bench folder                       default ~/frappe-bench (reused if it exists)
#   SITE           site name                          default hmis.localhost
#   ADMIN_PASSWORD Administrator password of the site prompted if empty
#   DB_ROOT_PASSWORD MariaDB root password            prompted if empty
#   HMIS_REPO      HMIS git URL                       default https://github.com/itgeektz/HMIS
#   HMIS_BRANCH    HMIS branch                        default main
#   UPDATE_V15=1   pull the latest version-15 of frappe, erpnext and hrms on an existing bench
#   SKIP_SYSTEM=1  skip apt, MariaDB, Redis, Node, wkhtmltopdf
#
# Run it as your normal Linux user (not root), from the Linux file system (~), not /mnt/c.

set -Eeuo pipefail

BENCH_DIR="${BENCH_DIR:-$HOME/frappe-bench}"
SITE="${SITE:-hmis.localhost}"
HMIS_REPO="${HMIS_REPO:-https://github.com/itgeektz/HMIS}"
HMIS_BRANCH="${HMIS_BRANCH:-main}"
NODE_MAJOR=18
V15=version-15

step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m!! %s\033[0m\n' "$*"; }
die() { printf '\033[1;31mxx %s\033[0m\n' "$*" >&2; exit 1; }
trap 'die "Failed at line $LINENO: $BASH_COMMAND"' ERR

# ----------------------------------------------------------------------------- checks
[ "$(id -u)" -ne 0 ] || warn "Running as root: bench files will be owned by root. Prefer the user who owns the bench."
SITE=$(echo "$SITE" | tr "[:upper:]" "[:lower:]")  # browsers send lower-case host names
grep -qi microsoft /proc/version 2>/dev/null || warn "This does not look like WSL; continuing anyway."
case "$BENCH_DIR" in /mnt/*) die "Put the bench in the Linux file system (e.g. ~/frappe-bench), not under /mnt: it is very slow and breaks file permissions.";; esac
. /etc/os-release
case "$VERSION_ID" in 22.04|24.04) ;; *) warn "Tested on Ubuntu 22.04 and 24.04; you have $PRETTY_NAME." ;; esac

if [ -z "${DB_ROOT_PASSWORD:-}" ]; then read -rsp "MariaDB root password (set now if new): " DB_ROOT_PASSWORD; echo; fi
if [ -z "${ADMIN_PASSWORD:-}" ]; then read -rsp "Administrator password for $SITE: " ADMIN_PASSWORD; echo; fi
[ -n "$DB_ROOT_PASSWORD" ] && [ -n "$ADMIN_PASSWORD" ] || die "Both passwords are needed."

svc() {  # start a service with or without systemd (WSL often runs without it)
	if pidof systemd >/dev/null 2>&1 && systemctl list-units >/dev/null 2>&1; then sudo systemctl enable --now "$1" >/dev/null 2>&1 || sudo systemctl restart "$1"
	else sudo service "$1" start || true; fi
}

# ----------------------------------------------------------------------------- system packages
if [ -z "${SKIP_SYSTEM:-}" ]; then
	step "System packages"
	sudo apt-get update -qq
	sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git curl wget cron software-properties-common \
		python3-dev python3-venv python3-pip pipx build-essential pkg-config libffi-dev libssl-dev \
		mariadb-server mariadb-client libmariadb-dev redis-server \
		xvfb libfontconfig1 libxrender1 libxext6 xfonts-75dpi xfonts-base fontconfig

	# Python: Frappe v15 needs 3.10 to 3.12
	PYV=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')
	case "$PYV" in 3.10|3.11|3.12) PYTHON=python3 ;;
		*) step "Python 3.11 (system has $PYV)"; sudo add-apt-repository -y ppa:deadsnakes/ppa; sudo apt-get update -qq
			sudo apt-get install -y -qq python3.11 python3.11-dev python3.11-venv; PYTHON=python3.11 ;;
	esac

	step "MariaDB (utf8mb4, root password)"
	sudo tee /etc/mysql/mariadb.conf.d/99-frappe.cnf >/dev/null <<'EOF'
[mysqld]
character-set-client-handshake = FALSE
character-set-server = utf8mb4
collation-server = utf8mb4_unicode_ci
innodb_file_per_table = 1
innodb_buffer_pool_size = 512M

[mysql]
default-character-set = utf8mb4
EOF
	svc mariadb
	sudo service mariadb restart >/dev/null 2>&1 || sudo systemctl restart mariadb  # load the utf8mb4 settings
	if ! mysql -uroot -p"$DB_ROOT_PASSWORD" -e "select 1" >/dev/null 2>&1; then
		# fresh install: root logs in by unix socket; add the password and keep socket login
		sudo mysql -e "ALTER USER 'root'@'localhost' IDENTIFIED VIA mysql_native_password USING PASSWORD('$DB_ROOT_PASSWORD') OR unix_socket; FLUSH PRIVILEGES;" \
			|| die "Could not set the MariaDB root password. If root already has another password, rerun with DB_ROOT_PASSWORD set to it."
	fi
	mysql -uroot -p"$DB_ROOT_PASSWORD" -e "select 1" >/dev/null || die "MariaDB root login failed."

	step "Redis"
	svc redis-server

	step "Node $NODE_MAJOR and yarn (nvm)"
	export NVM_DIR="$HOME/.nvm"
	[ -s "$NVM_DIR/nvm.sh" ] || curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash
	set +u  # nvm does not run with nounset
	# shellcheck disable=SC1091
	. "$NVM_DIR/nvm.sh"
	nvm install "$NODE_MAJOR" >/dev/null && nvm alias default "$NODE_MAJOR" >/dev/null
	set -u
	npm install -g yarn >/dev/null

	step "wkhtmltopdf 0.12.6 (patched Qt, for PDF prints)"
	if ! wkhtmltopdf --version 2>/dev/null | grep -q "with patched qt"; then
		ARCH=$(dpkg --print-architecture)
		DEB="wkhtmltox_0.12.6.1-2.jammy_${ARCH}.deb"
		wget -q -O "/tmp/$DEB" "https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-2/$DEB"
		sudo apt-get install -y -qq "/tmp/$DEB"
	fi

	step "bench CLI"
	if ! command -v bench >/dev/null; then pipx ensurepath >/dev/null; pipx install frappe-bench; export PATH="$HOME/.local/bin:$PATH"; fi
else
	PYTHON=python3
	export NVM_DIR="$HOME/.nvm"
	set +u
	# shellcheck disable=SC1091
	if [ -s "$NVM_DIR/nvm.sh" ]; then . "$NVM_DIR/nvm.sh"; fi
	set -u
	svc mariadb; svc redis-server
fi

command -v bench >/dev/null || die "bench not found on PATH."
command -v node >/dev/null && command -v yarn >/dev/null || die "node and yarn are needed (rerun without SKIP_SYSTEM)."
echo "bench $(bench --version 2>/dev/null) · node $(node -v) · $($PYTHON --version)"

# ----------------------------------------------------------------------------- bench
if [ -d "$BENCH_DIR/apps/frappe" ]; then
	step "Using the existing bench at $BENCH_DIR"
	cd "$BENCH_DIR"
	FV=$(./env/bin/python -c "import frappe; print(frappe.__version__)" 2>/dev/null || echo "?")
	case "$FV" in 15.*) echo "Frappe $FV" ;; *) die "This bench runs Frappe $FV, not v15. Use another BENCH_DIR." ;; esac
else
	step "New bench (Frappe $V15) at $BENCH_DIR"
	cd "$(dirname "$BENCH_DIR")"
	bench init --frappe-branch "$V15" --python "$(command -v "$PYTHON")" "$(basename "$BENCH_DIR")"
	cd "$BENCH_DIR"
fi

# ----------------------------------------------------------------------------- apps
app_branch() { git -C "apps/$1" rev-parse --abbrev-ref HEAD 2>/dev/null || true; }

for app in erpnext hrms; do
	if [ -d "apps/$app" ]; then
		b=$(app_branch "$app")
		[ "$b" = "$V15" ] || warn "$app is on branch '$b', expected $V15. Frappe, ERPNext and HRMS must be on the same major version."
	else
		step "Get $app ($V15)"
		bench get-app --branch "$V15" "$app" "https://github.com/frappe/$app"
	fi
done

if [ -n "${UPDATE_V15:-}" ]; then
	step "bench update: latest $V15 of frappe, erpnext, hrms (and HMIS); backs up all sites first"
	bench update
fi

if [ -d apps/hmis ]; then
	step "Update HMIS ($HMIS_BRANCH)"
	git -C apps/hmis fetch -q origin "$HMIS_BRANCH" && git -C apps/hmis checkout -q "$HMIS_BRANCH" && git -C apps/hmis pull -q --ff-only origin "$HMIS_BRANCH"
	./env/bin/pip install -q -e apps/hmis
else
	step "Get HMIS ($HMIS_BRANCH)"
	bench get-app --branch "$HMIS_BRANCH" hmis "$HMIS_REPO" \
		|| die "Could not clone $HMIS_REPO. For a private repo use HMIS_REPO=git@github.com:itgeektz/HMIS.git (SSH key) or a URL with a token."
fi

# HMIS replaces healthcare, hms_tz and regency: it must come after them in apps.txt
for old in healthcare hms_tz regency; do
	if grep -qx "$old" sites/apps.txt; then
		warn "$old is on this bench. Back up every site, then follow 'Moving existing sites' in the test checklist (install-app hmis or migrate twice)."
		grep -vx hmis sites/apps.txt > /tmp/apps.txt && echo hmis >> /tmp/apps.txt && cp /tmp/apps.txt sites/apps.txt
	fi
done

# ----------------------------------------------------------------------------- site
if [ -d "sites/$SITE" ]; then
	step "Site $SITE exists: install missing apps and migrate"
	have=$(bench --site "$SITE" list-apps 2>/dev/null || true)
	for app in erpnext hrms hmis; do echo "$have" | grep -qw "$app" || bench --site "$SITE" install-app "$app"; done
	bench --site "$SITE" migrate
else
	step "New site $SITE with ERPNext, HRMS and HMIS"
	bench new-site "$SITE" --db-root-password "$DB_ROOT_PASSWORD" --admin-password "$ADMIN_PASSWORD" \
		--install-app erpnext --install-app hrms --install-app hmis
fi
bench --site "$SITE" set-config developer_mode 0 >/dev/null
bench --site "$SITE" enable-scheduler
bench use "$SITE"

step "Build assets"
bench build --app hmis || bench build

step "Check"
bench --site "$SITE" list-apps
./env/bin/python -c "import frappe, hmis; print('Frappe', frappe.__version__, '· HMIS', hmis.__version__)"

cat <<EOF

Done.
  Start:   cd $BENCH_DIR && bench start
  Open:    http://$SITE:8000  (Windows resolves *.localhost to WSL; else use http://localhost:8000)
  Login:   Administrator / the password you entered, then finish the setup wizard.

Next time WSL starts without systemd, start the services first:
  sudo service mariadb start && sudo service redis-server start
EOF
