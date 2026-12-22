#!/bin/sh
# Grafana datasource bootstrap (Prometheus + optional BioETL Ops HTTP).
# Loki, Tempo, and Quarantine Explorer were removed from the shipping surface.
#
# Fallback contract (default):
# - Grafana UI MUST start (exec /run.sh) even when Ops HTTP / identity / plugin
#   steps fail. Those failures only defer trust datasources.
# - Ops trust failures are fatal only when BIOETL_GRAFANA_REQUIRE_OPS_HTTP=1
#   (audit/render fail-closed).
# - Ops ready poll (soft default): 5×1s (~5s) — do NOT block Grafana for ~60s
#   when bioetl is late (that caused restart thrash / "stack fell").
# - Ops ready poll (REQUIRE_OPS_HTTP=1): 30×2s (~60s) unless overridden.
# - Override: BIOETL_GRAFANA_OPS_READY_ATTEMPTS / BIOETL_GRAFANA_OPS_READY_SLEEP_SEC.
# - Prometheus is provisioned BEFORE the Ops poll so a slow bioetl never blocks
#   the core datasource path.
# - Dashboard UX is fail-closed: soft fallback provisions the same five UIDs
#   from a static Prometheus-only notice profile. Full dashboards are selected
#   only after Prometheus, Ops HTTP identity and the Infinity plugin are ready. An invalid
#   model snapshot blocks startup before Grafana can read partial inputs.
# - BIOETL_OPS_HTTP_URL is validated before any HTTP probe.
# - A bounded late-identity watcher may request one restart after soft timeout.
#   A persistent shared claim prevents repeated or competing recovery restarts.
#
# shellcheck disable=SC2039,SC3043
set -u

TARGET_DIR="${BIOETL_GRAFANA_DATASOURCE_TARGET_DIR:-/etc/grafana/provisioning/datasources}"
CORE_DIR="${BIOETL_GRAFANA_DATASOURCE_CORE_DIR:-/etc/bioetl-grafana/datasources-core}"
DASHBOARD_PROVIDER_TARGET_DIR="${BIOETL_GRAFANA_DASHBOARD_PROVIDER_TARGET_DIR:-/etc/grafana/provisioning/dashboards}"
DASHBOARD_PROVIDER_FULL_DIR="${BIOETL_GRAFANA_DASHBOARD_PROVIDER_FULL_DIR:-/etc/bioetl-grafana/dashboard-providers/full}"
DASHBOARD_PROVIDER_FALLBACK_DIR="${BIOETL_GRAFANA_DASHBOARD_PROVIDER_FALLBACK_DIR:-/etc/bioetl-grafana/dashboard-providers/prometheus-only}"
DASHBOARD_MODEL_SOURCE_DIR="${BIOETL_GRAFANA_DASHBOARD_MODEL_SOURCE_DIR:-}"
DASHBOARD_MODEL_TARGET_DIR="${BIOETL_GRAFANA_DASHBOARD_MODEL_TARGET_DIR:-/var/lib/grafana}"
STATUS_FILE="${BIOETL_GRAFANA_BOOTSTRAP_STATUS_FILE:-/var/lib/grafana/bioetl-bootstrap-status.json}"
RUN_SCRIPT="${BIOETL_GRAFANA_RUN_SCRIPT:-/run.sh}"
RENDERING_SERVER_URL="${GF_RENDERING_SERVER_URL:-}"
STALE_RENDERER_PLUGIN_DIR="/var/lib/grafana/plugins/grafana-image-renderer"
EXPECTED_RUNTIME_SOURCE_ID="${BIOETL_EXPECTED_RUNTIME_SOURCE_ID:-unmanaged}"
REQUIRE_OPS_HTTP="${BIOETL_GRAFANA_REQUIRE_OPS_HTTP:-0}"
OPS_HTTP_STATE_DEFERRED="deferred"
LATE_RECOVERY_STATE_FAILED="failed"
OPS_HTTP_STATE_FAILED="${LATE_RECOVERY_STATE_FAILED}"
DASHBOARD_PROFILE_FAILED="${LATE_RECOVERY_STATE_FAILED}"

# Soft vs fail-closed poll budgets (host/compose may still override explicitly).
if [ "${REQUIRE_OPS_HTTP}" = "1" ]; then
  OPS_READY_ATTEMPTS="${BIOETL_GRAFANA_OPS_READY_ATTEMPTS:-30}"
  OPS_READY_SLEEP_SEC="${BIOETL_GRAFANA_OPS_READY_SLEEP_SEC:-2}"
else
  OPS_READY_ATTEMPTS="${BIOETL_GRAFANA_OPS_READY_ATTEMPTS:-5}"
  OPS_READY_SLEEP_SEC="${BIOETL_GRAFANA_OPS_READY_SLEEP_SEC:-1}"
fi

if [ -z "${BIOETL_OPS_HTTP_URL:-}" ]; then
  # Docker-internal compose service name on the monitoring network (ADR-010 local-only).
  BIOETL_OPS_HTTP_URL="http://bioetl:8000"  # NOSONAR - docker-internal service URL
fi
export BIOETL_OPS_HTTP_URL

OPS_HTTP_STATE="${OPS_HTTP_STATE_DEFERRED}"
OPS_HTTP_REASON="not_checked"
OPS_HTTP_URL_VALID=0
SOURCE_ID_MATCHED=0
CATALOG_PREPARED=0
IDENTITY_VALID=0
DASHBOARD_PROFILE="not_selected"
DASHBOARD_REASON="not_checked"
PROMETHEUS_STATE="not_checked"
BOOTSTRAP_ERRORS=0
LATE_RECOVERY_ROOT="$(dirname "${STATUS_FILE}")/bioetl-late-cutover"
LATE_RECOVERY_CLAIM="${LATE_RECOVERY_ROOT}/${EXPECTED_RUNTIME_SOURCE_ID}.claim"
LATE_RECOVERY_OWNER="${LATE_RECOVERY_CLAIM}/owner"
LATE_RECOVERY_LEASE="${LATE_RECOVERY_ROOT}/${EXPECTED_RUNTIME_SOURCE_ID}.lease"
LATE_RECOVERY_STATE="disabled"
LATE_RECOVERY_INSTANCE=""
LATE_RECOVERY_DEADLINE=0
LATE_RECOVERY_STARTED=0
# A cold Docker Desktop boot can delay both HTTP servers by more than 30m.
# Keep the UI non-blocking and bound this watcher to the current process.
LATE_RECOVERY_WINDOW=2700
LATE_RECOVERY_HEALTHY_SINCE=""
LATE_RECOVERY_FOREGROUND=$$

log() {
  echo "[bioetl-grafana] $*"
  return 0
}
log_warn() {
  echo "[bioetl-grafana] WARN: $*" >&2
  return 0
}
log_err() {
  echo "[bioetl-grafana] ERROR: $*" >&2
  return 0
}

note_error() {
  BOOTSTRAP_ERRORS=$((BOOTSTRAP_ERRORS + 1))
  local _message="$1"
  log_warn "${_message}"
  return 0
}

# Validate Ops HTTP base URL before any wget/HTTP call.
is_valid_ops_http_url() {
  _url="$1"
  if [ -z "${_url}" ]; then
    return 1
  fi
  if printf '%s' "${_url}" | grep -Eq '[[:space:]]'; then
    return 1
  fi
  case "${_url}" in
    http://|https://|http:///|https:///) return 1 ;;
    *) ;;
  esac
  if ! printf '%s' "${_url}" | grep -Eq \
    '^https?://([A-Za-z0-9._-]+|\[[0-9a-fA-F:.]+\])(:[0-9]{1,5})?(/[^[:space:]]*)?$'; then
    return 1
  fi
  if printf '%s' "${_url}" | grep -Eq '^https?://[^/]*@'; then
    return 1
  fi
  return 0
}

# POSIX awk runs once per snapshot. Read literal arguments rather than -v
# assignments, which can interpret backslash escapes before serialization.
write_status_json() {
  local _status_source_id="$1"
  LC_ALL=C awk '
    function quote(value,    out, i, c) {
      out = "\""
      for (i = 1; i <= length(value); ++i) {
        c = substr(value, i, 1)
        out = out ((c in escape) ? escape[c] : c)
      }
      return out "\""
    }
    BEGIN {
      escape["\""] = "\\\""
      escape["\\"] = "\\\\"
      for (i = 1; i < 32; ++i)
        escape[sprintf("%c", i)] = sprintf("\\u%04x", i)
      print "{"
      for (i = 1; i < ARGC; i += 2)
        printf "  \"%s\": %s%s\n", ARGV[i], quote(ARGV[i + 1]), (i + 2 < ARGC ? "," : "")
      print "}"
      exit
    }
  ' \
    ops_http "$OPS_HTTP_STATE" \
    reason "$OPS_HTTP_REASON" \
    ops_url_valid "$OPS_HTTP_URL_VALID" \
    require_ops_http "$REQUIRE_OPS_HTTP" \
    expected_runtime_source_id_valid "$IDENTITY_VALID" \
    source_id_matched "$SOURCE_ID_MATCHED" \
    catalog_prepared "$CATALOG_PREPARED" \
    dashboard_profile "$DASHBOARD_PROFILE" \
    dashboard_reason "$DASHBOARD_REASON" \
    prometheus "$PROMETHEUS_STATE" \
    ready_attempts "$OPS_READY_ATTEMPTS" \
    ready_sleep_sec "$OPS_READY_SLEEP_SEC" \
    bootstrap_errors "$BOOTSTRAP_ERRORS" \
    late_recovery_state "$LATE_RECOVERY_STATE" \
    late_recovery_source_id "${_status_source_id}" \
    late_recovery_instance "$LATE_RECOVERY_INSTANCE" \
    late_recovery_deadline "$LATE_RECOVERY_DEADLINE"
}

write_bootstrap_status() {
  status_dir="$(dirname "${STATUS_FILE}")"
  if ! mkdir -p "${status_dir}" 2>/dev/null; then
    log_warn "cannot create status dir ${status_dir}"
    return 0
  fi
  _late_status_source=""
  [ "${IDENTITY_VALID}" -ne 1 ] || _late_status_source="${EXPECTED_RUNTIME_SOURCE_ID}"
  status_tmp="${STATUS_FILE}.tmp.$$"
  # Approved diagnostic fields only — never serialize the raw Ops HTTP URL.
  if ! write_status_json "${_late_status_source}" > "${status_tmp}"; then
    rm -f "${status_tmp}" 2>/dev/null || true
    log_warn "cannot write ${STATUS_FILE}"
    return 0
  fi
  mv -f "${status_tmp}" "${STATUS_FILE}" 2>/dev/null || log_warn "cannot replace ${STATUS_FILE}"
  log "bootstrap status written to ${STATUS_FILE} (ops_http=${OPS_HTTP_STATE})"
}

# Managed provider files declare individual JSON models under the data path.
validate_dashboard_model_paths() (
  _snapshot="$1"
  shift
  _found=0
  for _provider in "$@"; do
    [ -f "${_provider}" ] || continue
    _found=1
    _paths="$(awk '$1 == "path:" {path = $2; gsub(/^["\047]|["\047]$/, "", path); print path}' "${_provider}")" || exit 1
    [ -n "${_paths}" ] || exit 1
    while IFS= read -r _path; do
      _relative="${_path#/var/lib/grafana/}"
      case "${_path}" in
        /var/lib/grafana/dashboards/*.json|/var/lib/grafana/dashboards-adaptive/*.json|/var/lib/grafana/dashboards-prometheus-only/*.json)
          case "${_relative}" in
            dashboards/service/*.json|dashboards-adaptive/service/*.json)
              _directory="${_relative%%/*}/service"
              _model="${_relative#*/service/}"
              ;;
            *)
              _directory="${_relative%%/*}"
              _model="${_relative#*/}"
              ;;
          esac
          case "${_model}" in
            */*) ;;
            *)
              if [ ! -L "${_snapshot}/${_relative%%/*}" ] && [ ! -L "${_snapshot}/${_directory}" ] &&
                [ -f "${_snapshot}/${_relative}" ] && [ ! -L "${_snapshot}/${_relative}" ]; then
                continue
              fi
              ;;
          esac
          ;;
        *)
          ;;
      esac
      log_err "dashboard provider ${_provider##*/} has an unavailable model path: ${_path}"
      exit 1
    done <<EOF
${_paths}
EOF
  done
  [ "${_found}" -eq 1 ]
)

# Keep provisioning paths stable across restarts so Grafana can compare
# checksums for the same provider and path. Copy before any provider starts.
snapshot_dashboard_models() (
  _staging="$1"
  cp -R "${DASHBOARD_PROVIDER_FULL_DIR}" "${_staging}/provider-full" || exit 1
  cp -R "${DASHBOARD_PROVIDER_FALLBACK_DIR}" "${_staging}/provider-fallback" || exit 1
  for _name in dashboards dashboards-adaptive dashboards-prometheus-only; do
    cp -R "${DASHBOARD_MODEL_SOURCE_DIR}/${_name}" "${_staging}/${_name}" || exit 1
  done
  for _name in dashboards dashboards-adaptive dashboards-prometheus-only; do
    _destination="${DASHBOARD_MODEL_TARGET_DIR}/${_name}"
    # Reject a detectable source change during capture before publishing files.
    diff -qr "${DASHBOARD_MODEL_SOURCE_DIR}/${_name}" "${_staging}/${_name}" || exit 1
    [ ! -L "${_destination}" ] || exit 1
    [ ! -e "${_destination}" ] || [ -d "${_destination}" ] || exit 1
    for _model in "${_staging}/${_name}/"*.json; do
      [ -f "${_model}" ] && [ ! -L "${_model}" ] || exit 1
    done
  done
  diff -qr "${DASHBOARD_PROVIDER_FULL_DIR}" "${_staging}/provider-full" || exit 1
  diff -qr "${DASHBOARD_PROVIDER_FALLBACK_DIR}" "${_staging}/provider-fallback" || exit 1
  for _provider_dir in "${_staging}/provider-full" "${_staging}/provider-fallback"; do
    validate_dashboard_model_paths "${_staging}" "${_provider_dir}/"*.yml "${_provider_dir}/"*.yaml || exit 1
  done
  for _name in dashboards dashboards-adaptive dashboards-prometheus-only; do
    _destination="${DASHBOARD_MODEL_TARGET_DIR}/${_name}"
    _previous="${_staging}.previous-${_name}"
    # Old bind mount placeholders may be root-owned. A rename within the
    # same writable parent leaves their parent directory entry unchanged.
    if [ -d "${_destination}" ]; then
      [ ! -e "${_previous}" ] && [ ! -L "${_previous}" ] || exit 1
      mv -T -- "${_destination}" "${_previous}" || exit 1
    fi
    if ! mv -T -- "${_staging}/${_name}" "${_destination}"; then
      if [ -d "${_previous}" ] && ! mv -T -- "${_previous}" "${_destination}"; then
        log_err "could not restore dashboard snapshot from ${_previous}"
      fi
      exit 1
    fi
    if [ -d "${_previous}" ]; then
      rm -rf -- "${_previous}" || log_warn "could not remove retired dashboard directory ${_previous}"
    fi
  done
)

provision_dashboard_profile() {
  _profile="$1"
  case "${_profile}" in
    full)
      _source_dir="${DASHBOARD_PROVIDER_FULL_DIR}"
      ;;
    prometheus_only)
      _source_dir="${DASHBOARD_PROVIDER_FALLBACK_DIR}"
      ;;
    *)
      note_error "unknown dashboard profile ${_profile}"
      return 1
      ;;
  esac

  case "${DASHBOARD_PROVIDER_TARGET_DIR}" in
    ""|/|/etc|/etc/grafana|/etc/grafana/provisioning)
      note_error "refusing unsafe dashboard provider target ${DASHBOARD_PROVIDER_TARGET_DIR:-<empty>}"
      return 1
      ;;
    *) ;;
  esac
  if [ ! -d "${_source_dir}" ]; then
    note_error "missing dashboard provider source ${_source_dir}"
    return 1
  fi
  set -- "${_source_dir}"/*.yml "${_source_dir}"/*.yaml
  _provider_found=0
  for _provider_file in "$@"; do
    if [ -f "${_provider_file}" ]; then
      _provider_found=1
      break
    fi
  done
  if [ "${_provider_found}" -ne 1 ]; then
    note_error "dashboard provider source ${_source_dir} has no YAML files"
    return 1
  fi
  if ! mkdir -p "${DASHBOARD_PROVIDER_TARGET_DIR}" 2>/dev/null; then
    note_error "cannot create ${DASHBOARD_PROVIDER_TARGET_DIR}"
    return 1
  fi
  rm -f "${DASHBOARD_PROVIDER_TARGET_DIR}"/*.yml \
    "${DASHBOARD_PROVIDER_TARGET_DIR}"/*.yaml 2>/dev/null || true
  for _provider_file in "$@"; do
    if [ -f "${_provider_file}" ] && \
      ! cp "${_provider_file}" "${DASHBOARD_PROVIDER_TARGET_DIR}/" 2>/dev/null; then
      note_error "failed to provision ${_profile} dashboard provider"
      rm -f "${DASHBOARD_PROVIDER_TARGET_DIR}"/*.yml \
        "${DASHBOARD_PROVIDER_TARGET_DIR}"/*.yaml 2>/dev/null || true
      return 1
    fi
  done
  DASHBOARD_PROFILE="${_profile}"
  log "provisioned dashboard profile ${DASHBOARD_PROFILE}"
  return 0
}

fail_or_defer_ops() {
  # A failed write can leave a partial file. Cleanup must precede strict exit.
  rm -f "${TARGET_DIR}/bioetl-ops-http.yml" 2>/dev/null || note_error "cannot remove Ops HTTP datasource"
  OPS_HTTP_REASON="$1"
  OPS_HTTP_STATE="${OPS_HTTP_STATE_DEFERRED}"
  if [ "${REQUIRE_OPS_HTTP}" = "1" ]; then
    OPS_HTTP_STATE="${OPS_HTTP_STATE_FAILED}"
    DASHBOARD_REASON="${OPS_HTTP_REASON}"
    write_bootstrap_status
    log_err "Ops HTTP required but unavailable (${OPS_HTTP_REASON})"
    exit 1
  fi
  log_warn "Ops HTTP deferred (${OPS_HTTP_REASON}); continuing with Prometheus-only fallback"
  return 0
}

provision_prometheus_only() {
  if ! mkdir -p "${TARGET_DIR}" 2>/dev/null; then
    note_error "cannot create ${TARGET_DIR}"
    return 1
  fi
  rm -f "${TARGET_DIR}"/*.yml 2>/dev/null || true
  if [ -f "${CORE_DIR}/prometheus.yml" ]; then
    if ! cp "${CORE_DIR}/prometheus.yml" "${TARGET_DIR}/prometheus.yml" 2>/dev/null; then
      note_error "failed to copy prometheus.yml"
      rm -f "${TARGET_DIR}/prometheus.yml" 2>/dev/null || true
      return 1
    fi
  else
    note_error "missing ${CORE_DIR}/prometheus.yml"
    return 1
  fi
  cat > "${TARGET_DIR}/00-retired-prune.yml" <<'EOF' || { note_error "failed to write prune yaml"; return 1; }
apiVersion: 1

deleteDatasources:
  - name: Loki
  - name: Tempo
  - name: Quarantine Explorer
  - name: Pushgateway
  - name: BioETL Ops HTTP
    orgId: 1
EOF
  return 0
}

provision_ops_http() {
  OPS_HTTP_YML="${TARGET_DIR}/bioetl-ops-http.yml"
  cat > "${OPS_HTTP_YML}" <<EOF || return 1
apiVersion: 1

datasources:
  - name: BioETL Ops HTTP
    type: yesoreyeram-infinity-datasource
    uid: bioetl-ops-http
    access: proxy
    # NOSONAR - docker-internal HTTP URL is safe (ADR-010 local-only monitoring network)
    url: ${BIOETL_OPS_HTTP_URL}
    editable: false
    jsonData:
      allowedHosts:
        # NOSONAR - docker-internal HTTP URL is safe (ADR-010 local-only monitoring network)
        - ${BIOETL_OPS_HTTP_URL}
      auth_method: none
EOF
  return 0
}

ensure_infinity_plugin() {
  INFINITY_PLUGIN_ID="yesoreyeram-infinity-datasource"
  INFINITY_PLUGIN_DIR="${BIOETL_INFINITY_PLUGIN_DIR:-/var/lib/grafana/plugins/${INFINITY_PLUGIN_ID}}"
  INFINITY_PLUGIN_VERSION="${BIOETL_INFINITY_PLUGIN_VERSION:-3.8.0}"
  INFINITY_INSTALLED_VERSION=""
  if [ -f "${INFINITY_PLUGIN_DIR}/plugin.json" ]; then
    INFINITY_INSTALLED_VERSION="$(
      sed -n 's/^[[:space:]]*"version":[[:space:]]*"\([^"]*\)".*/\1/p' \
        "${INFINITY_PLUGIN_DIR}/plugin.json" 2>/dev/null | head -n 1
    )" || INFINITY_INSTALLED_VERSION=""
  fi
  if [ "${INFINITY_INSTALLED_VERSION}" = "${INFINITY_PLUGIN_VERSION}" ]; then
    return 0
  fi
  log "installing ${INFINITY_PLUGIN_ID} ${INFINITY_PLUGIN_VERSION} (found ${INFINITY_INSTALLED_VERSION:-missing})"
  rm -rf -- "${INFINITY_PLUGIN_DIR}" 2>/dev/null || true
  if grafana cli --pluginsDir /var/lib/grafana/plugins plugins install \
    "${INFINITY_PLUGIN_ID}" "${INFINITY_PLUGIN_VERSION}"; then
    return 0
  fi
  return 1
}

# Use kernel monotonic time and process identity: a lease from an earlier
# container/PID incarnation must never block a later managed recovery.
late_recovery_now() {
  read -r _uptime _rest < /proc/uptime || return 1
  printf '%s\n' "${_uptime%%.*}"
}

late_recovery_process_start() {
  sed 's/^[^)]*) //' "/proc/${LATE_RECOVERY_FOREGROUND}/stat" 2>/dev/null | awk '{print $20}'
}

late_recovery_alive() {
  kill -0 "${LATE_RECOVERY_FOREGROUND}" 2>/dev/null &&
    [ "$(late_recovery_process_start)" = "${LATE_RECOVERY_PROCESS_START}" ]
}

late_recovery_release() {
  # Remove only our lease, never a new bootstrap's activity or persistent claim.
  if [ "$(cat "${LATE_RECOVERY_LEASE}" 2>/dev/null)" = "${LATE_RECOVERY_LEASE_VALUE}" ]; then
    rm -f "${LATE_RECOVERY_LEASE}" 2>/dev/null || true
  fi
}

late_recovery_finish() {
  LATE_RECOVERY_STATE="$1"
  write_bootstrap_status
  late_recovery_release
}

catalog_prepared_payload() {
  # Older backends have no preparation gate. For a backend advertising it,
  # admit a full profile only after its bounded startup validation succeeds.
  local _catalog_payload="$1"
  if ! printf '%s' "${_catalog_payload}" | grep -Eq '"catalog_prepared"[[:space:]]*:'; then
    return 0
  fi
  printf '%s' "${_catalog_payload}" | grep -Eq '"catalog_prepared"[[:space:]]*:[[:space:]]*true([,}[:space:]]|$)'
}

late_recovery_identity() {
  _late_payload="$(late_recovery_fetch "${OPS_READY_URL}")" || return 1
  if printf '%s' "${_late_payload}" | grep -Eq \
    "\"runtime_source_id\"[[:space:]]*:[[:space:]]*\"${EXPECTED_RUNTIME_SOURCE_ID}\""; then
    catalog_prepared_payload "${_late_payload}"
    return $?
  fi
  if printf '%s' "${_late_payload}" | grep -Eq \
    '"runtime_source_id"[[:space:]]*:[[:space:]]*"[0-9a-f]{64}"'; then
    return 2
  fi
  return 1
}

late_recovery_health() {
  _late_health="$(late_recovery_fetch http://127.0.0.1:3000/api/health)" || return 1
  printf '%s' "${_late_health}" | grep -Eq '"database"[[:space:]]*:[[:space:]]*"ok"'
}

late_recovery_fetch() {
  local _late_fetch_url="$1"
  _late_fetch_now="$(late_recovery_now)" || return 1
  _late_fetch_timeout=$((LATE_RECOVERY_DEADLINE - _late_fetch_now))
  [ "${_late_fetch_timeout}" -gt 0 ] || return 1
  [ "${_late_fetch_timeout}" -le 3 ] || _late_fetch_timeout=3
  wget -qO- -T "${_late_fetch_timeout}" "${_late_fetch_url}" 2>/dev/null
}

late_recovery_watch() {
  trap 'late_recovery_release' 0
  trap 'exit 0' HUP INT TERM
  _late_attempt=0
  # The monotonic deadline also bounds slow probes. Keep a second bound
  # for a stalled clock without exhausting attempts on fast refusals.
  while [ "${_late_attempt}" -lt "$((LATE_RECOVERY_WINDOW / 5))" ]; do
    late_recovery_alive || { late_recovery_finish stopped; return; }
    _late_now="$(late_recovery_now)" || { late_recovery_finish "${LATE_RECOVERY_STATE_FAILED}"; return; }
    [ "${_late_now}" -lt "${LATE_RECOVERY_DEADLINE}" ] || break
    _late_attempt=$((_late_attempt + 1))
    late_recovery_identity
    _late_identity=$?
    if [ "${_late_identity}" -eq 2 ]; then
      OPS_HTTP_STATE="${OPS_HTTP_STATE_DEFERRED}"
      OPS_HTTP_REASON="identity_mismatch"
      SOURCE_ID_MATCHED=0
      late_recovery_finish mismatch
      return
    fi
    if [ "${_late_identity}" -eq 0 ] && late_recovery_health; then
      _late_now="$(late_recovery_now)" || { late_recovery_finish "${LATE_RECOVERY_STATE_FAILED}"; return; }
      if [ -z "${LATE_RECOVERY_HEALTHY_SINCE}" ]; then
        LATE_RECOVERY_HEALTHY_SINCE="${_late_now}"
      fi
      if [ "${_late_now}" -lt "${LATE_RECOVERY_DEADLINE}" ] &&
        [ "$((_late_now - LATE_RECOVERY_HEALTHY_SINCE))" -ge 10 ] && late_recovery_alive; then
        # Revalidate immediately before claiming; foreign identity never restarts.
        late_recovery_identity
        _late_identity=$?
        if [ "${_late_identity}" -eq 2 ]; then
          OPS_HTTP_STATE="${OPS_HTTP_STATE_DEFERRED}"
          OPS_HTTP_REASON="identity_mismatch"
          SOURCE_ID_MATCHED=0
          late_recovery_finish mismatch
          return
        fi
        if [ "${_late_identity}" -eq 0 ]; then
          _late_now="$(late_recovery_now)" || { late_recovery_finish "${LATE_RECOVERY_STATE_FAILED}"; return; }
          [ "${_late_now}" -lt "${LATE_RECOVERY_DEADLINE}" ] || break
          late_recovery_alive || { late_recovery_finish stopped; return; }
          if [ "${LATE_RECOVERY_STATE}" = "confirming_full" ]; then
            # owner is the exclusive claim marker; the directory must be empty to clear.
            rm -f "${LATE_RECOVERY_OWNER}"
            if rmdir "${LATE_RECOVERY_CLAIM}" 2>/dev/null; then
              late_recovery_finish complete
            else
              late_recovery_finish "${LATE_RECOVERY_STATE_FAILED}"
            fi
            return
          fi
          # Directory success is not exclusive on every supported coreutils.
          # Both watcher and manager elect ownership through the same owner file.
          if ! mkdir "${LATE_RECOVERY_CLAIM}" 2>/dev/null ||
             ! (set -C; : > "${LATE_RECOVERY_OWNER}") 2>/dev/null; then
            late_recovery_finish blocked
            return
          fi
          LATE_RECOVERY_STATE="restart_requested"
          write_bootstrap_status
          if ! kill -TERM "${LATE_RECOVERY_FOREGROUND}" 2>/dev/null; then
            late_recovery_finish "${LATE_RECOVERY_STATE_FAILED}"
          fi
          return
        fi
      fi
    else
      LATE_RECOVERY_HEALTHY_SINCE=""
    fi
    _late_now="$(late_recovery_now)" || { late_recovery_finish "${LATE_RECOVERY_STATE_FAILED}"; return; }
    _late_remaining=$((LATE_RECOVERY_DEADLINE - _late_now))
    [ "${_late_remaining}" -gt 0 ] || break
    _late_pause=5
    # Back off after a minute of cold start. Once both probes pass, take
    # consecutive samples at the normal cadence before claiming a restart.
    if [ -z "${LATE_RECOVERY_HEALTHY_SINCE}" ] &&
      [ "$((_late_now - LATE_RECOVERY_STARTED))" -ge 60 ]; then
      _late_pause=30
    fi
    [ "${_late_remaining}" -le "${_late_pause}" ] || _late_remaining=${_late_pause}
    sleep "${_late_remaining}"
  done
  late_recovery_finish expired
}

start_late_recovery() {
  [ "${REQUIRE_OPS_HTTP}" = "0" ] && [ "${IDENTITY_VALID}" -eq 1 ] &&
    [ "${OPS_HTTP_URL_VALID}" -eq 1 ] || return 0
  if [ "${OPS_HTTP_STATE}" = "ready" ] && [ "${DASHBOARD_PROFILE}" = "full" ] &&
    [ "${BOOTSTRAP_ERRORS}" -eq 0 ] && [ -f "${LATE_RECOVERY_OWNER}" ]; then
    LATE_RECOVERY_STATE="confirming_full"
  elif { [ "${OPS_HTTP_REASON}" = "identity_timeout_or_unreachable" ] ||
    [ "${OPS_HTTP_REASON}" = "catalog_not_ready" ]; } &&
    [ "${PROMETHEUS_STATE}" = "ready" ] &&
    [ "${DASHBOARD_PROFILE}" = "prometheus_only" ]; then
    if [ -d "${LATE_RECOVERY_CLAIM}" ]; then
      LATE_RECOVERY_STATE="blocked"
      return 0
    fi
    LATE_RECOVERY_STATE="waiting"
  else
    return 0
  fi
  LATE_RECOVERY_STARTED="$(late_recovery_now)" || { LATE_RECOVERY_STATE="${LATE_RECOVERY_STATE_FAILED}"; return 0; }
  LATE_RECOVERY_PROCESS_START="$(late_recovery_process_start)"
  LATE_RECOVERY_BOOT_ID="$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)"
  case "${LATE_RECOVERY_PROCESS_START}" in
    ''|*[!0-9]*) LATE_RECOVERY_STATE="${LATE_RECOVERY_STATE_FAILED}"; return 0 ;;
    *) ;;
  esac
  [ -n "${LATE_RECOVERY_BOOT_ID}" ] || { LATE_RECOVERY_STATE="${LATE_RECOVERY_STATE_FAILED}"; return 0; }
  LATE_RECOVERY_DEADLINE=$((LATE_RECOVERY_STARTED + LATE_RECOVERY_WINDOW))
  LATE_RECOVERY_INSTANCE="${LATE_RECOVERY_FOREGROUND}:${LATE_RECOVERY_PROCESS_START}:${LATE_RECOVERY_BOOT_ID}"
  LATE_RECOVERY_LEASE_VALUE="${LATE_RECOVERY_FOREGROUND} ${LATE_RECOVERY_PROCESS_START} ${LATE_RECOVERY_BOOT_ID} ${LATE_RECOVERY_DEADLINE}"
  if ! mkdir -p "${LATE_RECOVERY_ROOT}" 2>/dev/null ||
    ! printf '%s\n' "${LATE_RECOVERY_LEASE_VALUE}" > "${LATE_RECOVERY_LEASE}"; then
    LATE_RECOVERY_STATE="${LATE_RECOVERY_STATE_FAILED}"
    return 0
  fi
  return 0
}

# --- Always provision Prometheus first (never blocked by Ops wait) ---
if provision_prometheus_only; then
  PROMETHEUS_STATE="ready"
else
  PROMETHEUS_STATE="failed"
  DASHBOARD_REASON="prometheus_provision_failed"
  log_warn "Prometheus provisioning incomplete"
fi

# --- URL gate: never issue HTTP without a validated base URL ---
if is_valid_ops_http_url "${BIOETL_OPS_HTTP_URL}"; then
  OPS_HTTP_URL_VALID=1
else
  OPS_HTTP_URL_VALID=0
  note_error "invalid BIOETL_OPS_HTTP_URL (refusing HTTP probe)"
  fail_or_defer_ops "invalid_ops_http_url"
fi

# --- identity / Ops ready gate (soft by default; skipped if URL invalid) ---
# Soft mode: short poll then Prometheus-only. Do not exit 1 on timeout.
# Fail-closed (REQUIRE_OPS_HTTP=1): longer poll, then exit 1 via fail_or_defer_ops.
if [ "${OPS_HTTP_URL_VALID}" -eq 1 ]; then
  if [ "${#EXPECTED_RUNTIME_SOURCE_ID}" -eq 64 ] && \
    ! printf '%s' "${EXPECTED_RUNTIME_SOURCE_ID}" | grep -Eq '[^0-9a-f]'; then
    IDENTITY_VALID=1
  else
    IDENTITY_VALID=0
  fi

  if [ "${IDENTITY_VALID}" -ne 1 ]; then
    # Default "unmanaged" / non-hex id: skip wait entirely (no 60s hang).
    fail_or_defer_ops "invalid_or_unmanaged_identity"
  else
    OPS_READY_URL="${BIOETL_OPS_HTTP_URL%/}/ops/control-plane/ready"
    if ! printf '%s' "${OPS_READY_URL}" | grep -Eq \
      '^https?://([A-Za-z0-9._-]+|\[[0-9a-fA-F:.]+\])(:[0-9]{1,5})?(/[^[:space:]]*)?$'; then
      note_error "refusing HTTP probe: derived ready URL failed validation"
      fail_or_defer_ops "invalid_ops_ready_url"
    else
      log "Ops HTTP ready poll: attempts=${OPS_READY_ATTEMPTS} sleep=${OPS_READY_SLEEP_SEC}s require=${REQUIRE_OPS_HTTP}"
      SOURCE_ID_ATTEMPT=1
      SEEN_FOREIGN_IDENTITY=0
      while [ "${SOURCE_ID_ATTEMPT}" -le "${OPS_READY_ATTEMPTS}" ]; do
        # NOSONAR - docker-internal HTTP URL is safe (ADR-010 local-only monitoring network)
        READY_PAYLOAD="$(wget -qO- -T 3 "${OPS_READY_URL}" 2>/dev/null || true)"
        if printf '%s' "${READY_PAYLOAD}" | grep -Eq \
          "\"runtime_source_id\"[[:space:]]*:[[:space:]]*\"${EXPECTED_RUNTIME_SOURCE_ID}\""; then
          SOURCE_ID_MATCHED=1
          if catalog_prepared_payload "${READY_PAYLOAD}"; then
            CATALOG_PREPARED=1
            break
          fi
        elif printf '%s' "${READY_PAYLOAD}" | grep -Eq \
          '"runtime_source_id"[[:space:]]*:[[:space:]]*"[0-9a-f]{64}"'; then
          SEEN_FOREIGN_IDENTITY=1
          SOURCE_ID_MATCHED=0
          log_warn "Ops HTTP ready returned a different runtime_source_id (foreign origin)"
          break
        fi
        SOURCE_ID_ATTEMPT=$((SOURCE_ID_ATTEMPT + 1))
        if [ "${SOURCE_ID_ATTEMPT}" -le "${OPS_READY_ATTEMPTS}" ]; then
          sleep "${OPS_READY_SLEEP_SEC}"
        fi
      done
      if [ "${SOURCE_ID_MATCHED}" -eq 1 ] && [ "${CATALOG_PREPARED}" -eq 1 ]; then
        OPS_HTTP_STATE="ready"
        OPS_HTTP_REASON="identity_matched"
        log "Ops HTTP identity matched after ${SOURCE_ID_ATTEMPT} attempt(s)"
      elif [ "${SEEN_FOREIGN_IDENTITY}" -eq 1 ]; then
        fail_or_defer_ops "identity_mismatch"
      elif [ "${SOURCE_ID_MATCHED}" -eq 1 ]; then
        fail_or_defer_ops "catalog_not_ready"
      else
        # Soft: defer + continue to /run.sh. Hard: exit 1 inside fail_or_defer_ops.
        fail_or_defer_ops "identity_timeout_or_unreachable"
      fi
    fi
  fi
fi

if [ "${OPS_HTTP_STATE}" = "ready" ]; then
  if ! provision_ops_http; then
    note_error "failed to materialize Ops HTTP datasource"
    fail_or_defer_ops "ops_http_provision_failed"
  elif ! ensure_infinity_plugin; then
    fail_or_defer_ops "infinity_plugin_install_failed"
  fi
fi

if [ "${PROMETHEUS_STATE}" = "failed" ] && [ "${REQUIRE_OPS_HTTP}" = "1" ]; then
  write_bootstrap_status
  log_err "Prometheus provisioning required but failed"
  exit 1
fi

# Select exactly one dashboard provider. The Prometheus-only profile contains
# static notices under the same five stable UIDs and therefore never evaluates
# an Ops HTTP panel while its datasource is intentionally absent.
DASHBOARD_STAGING=""
if [ -n "${DASHBOARD_MODEL_SOURCE_DIR}" ]; then
  DASHBOARD_STAGING="$(mktemp -d "${DASHBOARD_MODEL_TARGET_DIR}/.bioetl-models.XXXXXX")" || DASHBOARD_STAGING=""
  _snapshot_result=1
  if [ -n "${DASHBOARD_STAGING}" ]; then
    snapshot_dashboard_models "${DASHBOARD_STAGING}"
    _snapshot_result=$?
  fi
  if [ "${_snapshot_result}" -ne 0 ]; then
    if [ -n "${DASHBOARD_STAGING}" ]; then
      rm -rf -- "${DASHBOARD_STAGING}" || log_warn "could not remove dashboard staging directory ${DASHBOARD_STAGING}"
    fi
    DASHBOARD_PROFILE="${DASHBOARD_PROFILE_FAILED}"
    DASHBOARD_REASON="dashboard_snapshot_failed"
    note_error "dashboard model snapshot failed"
    write_bootstrap_status
    exit 1
  fi
  trap 'rm -rf -- "${DASHBOARD_STAGING}" || log_warn "could not remove dashboard staging directory ${DASHBOARD_STAGING}"' EXIT
  DASHBOARD_PROVIDER_FULL_DIR="${DASHBOARD_STAGING}/provider-full"
  DASHBOARD_PROVIDER_FALLBACK_DIR="${DASHBOARD_STAGING}/provider-fallback"
fi
if [ "${OPS_HTTP_STATE}" = "ready" ] && [ "${PROMETHEUS_STATE}" = "ready" ]; then
  if provision_dashboard_profile "full"; then
    DASHBOARD_REASON="full_provisioned"
  else
    DASHBOARD_PROFILE="${DASHBOARD_PROFILE_FAILED}"
    DASHBOARD_REASON="full_provider_provision_failed"
    if [ "${REQUIRE_OPS_HTTP}" = "1" ]; then
      write_bootstrap_status
      log_err "full dashboard profile required but provisioning failed"
      exit 1
    fi
  fi
elif [ "${PROMETHEUS_STATE}" = "ready" ]; then
  DASHBOARD_REASON="${OPS_HTTP_REASON}"
fi
if [ "${DASHBOARD_PROFILE}" != "full" ]; then
  log_warn "full dashboard profile unavailable (${DASHBOARD_REASON}); attempting static fallback"
  # The copied models are writable and independent of the canonical sources.
  # Use only bounded reason identifiers, never raw datasource URLs.
  if [ -n "${DASHBOARD_STAGING}" ]; then
    if [ "${OPS_HTTP_STATE}" = "ready" ]; then
      _fallback_notice="Ops HTTP is ready; full dashboard profile unavailable (${DASHBOARD_REASON})."
    else
      _fallback_notice="Ops HTTP datasource is unavailable (${DASHBOARD_REASON}); exact run evidence cannot be queried."
    fi
    for _model in "${DASHBOARD_MODEL_TARGET_DIR}/dashboards-prometheus-only/"bioetl-*.json; do
      if ! sed "s/[*][*]Fallback reason:[*][*] Full dashboard profile unavailable[.]/**Fallback reason:** ${_fallback_notice}/" "${_model}" > "${DASHBOARD_STAGING}/fallback-notice.json" ||
        ! mv -f "${DASHBOARD_STAGING}/fallback-notice.json" "${_model}"; then
        DASHBOARD_PROFILE="${DASHBOARD_PROFILE_FAILED}"
        DASHBOARD_REASON="fallback_notice_failed"
        write_bootstrap_status
        exit 1
      fi
    done
  fi
  if ! provision_dashboard_profile "prometheus_only"; then
    DASHBOARD_PROFILE="${DASHBOARD_PROFILE_FAILED}"
    DASHBOARD_REASON="fallback_provider_provision_failed"
  fi
fi

if [ -n "${DASHBOARD_STAGING}" ]; then
  rm -rf -- "${DASHBOARD_STAGING}" || log_warn "could not remove dashboard staging directory ${DASHBOARD_STAGING}"
  trap - EXIT
fi

log "Ops HTTP url_valid=${OPS_HTTP_URL_VALID} state=${OPS_HTTP_STATE} reason=${OPS_HTTP_REASON}"
if [ "${DASHBOARD_PROFILE}" = "full" ] && [ "${BOOTSTRAP_ERRORS}" -eq 0 ]; then
  log "provisioned Prometheus + BioETL Ops HTTP (no Loki/Tempo/Quarantine Explorer)"
else
  log_warn "dashboard_profile=${DASHBOARD_PROFILE} dashboard_reason=${DASHBOARD_REASON} prometheus=${PROMETHEUS_STATE} ops_http=${OPS_HTTP_STATE} bootstrap_errors=${BOOTSTRAP_ERRORS}"
fi

if [ -n "${RENDERING_SERVER_URL}" ] && [ -d "${STALE_RENDERER_PLUGIN_DIR}" ]; then
  rm -rf "${STALE_RENDERER_PLUGIN_DIR}" 2>/dev/null || true
  log "removed stale local grafana-image-renderer plugin for remote renderer mode"
fi

if [ ! -x "${RUN_SCRIPT}" ] && [ ! -f "${RUN_SCRIPT}" ]; then
  log_err "${RUN_SCRIPT} missing; cannot start Grafana"
  exit 1
fi
start_late_recovery
write_bootstrap_status
case "${LATE_RECOVERY_STATE}" in
  waiting|confirming_full) late_recovery_watch & ;;
  *) ;;
esac
log "starting Grafana (/run.sh) with ops_http=${OPS_HTTP_STATE} dashboard_profile=${DASHBOARD_PROFILE}"
exec "${RUN_SCRIPT}"
