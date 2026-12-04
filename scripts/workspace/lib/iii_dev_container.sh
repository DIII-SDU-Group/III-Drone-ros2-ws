#!/usr/bin/env bash

# Host-to-devcontainer transport for iii-dev. This file is sourced by the
# dispatcher and deliberately owns no runtime behavior.

III_DEV_DOCKER_BIN="${III_DEV_DOCKER_BIN:-docker}"
III_DEV_CONTAINER_USER="${III_DEV_CONTAINER_USER:-iii}"
III_DEV_CONTAINER_WORKSPACE="${III_DEV_CONTAINER_WORKSPACE:-/home/iii/ws}"

iii_dev_error() {
    printf 'iii-dev: %s\n' "$*" >&2
}

iii_dev_die() {
    iii_dev_error "$@"
    return 1
}

iii_dev_require_docker() {
    command -v "${III_DEV_DOCKER_BIN}" >/dev/null 2>&1 ||
        iii_dev_die "Docker is not installed or III_DEV_DOCKER_BIN is invalid."
    "${III_DEV_DOCKER_BIN}" info >/dev/null 2>&1 ||
        iii_dev_die "Docker is unavailable. Is the daemon running and accessible?"
}

iii_dev_running_containers() {
    "${III_DEV_DOCKER_BIN}" ps \
        --filter "label=devcontainer.local_folder=${III_DEV_WORKSPACE_ROOT}" \
        --format '{{.ID}}\t{{.Names}}'
}

iii_dev_all_containers() {
    "${III_DEV_DOCKER_BIN}" ps -a \
        --filter "label=devcontainer.local_folder=${III_DEV_WORKSPACE_ROOT}" \
        --format '{{.ID}}\t{{.Names}}\t{{.Status}}'
}

iii_dev_container_id() {
    local rows
    local -a containers=()

    iii_dev_require_docker || return
    rows="$(iii_dev_running_containers)" || return
    while IFS=$'\t' read -r container_id _container_name; do
        [[ -n "${container_id}" ]] && containers+=("${container_id}")
    done <<< "${rows}"

    if ((${#containers[@]} == 0)); then
        iii_dev_error "No running devcontainer is associated with ${III_DEV_WORKSPACE_ROOT}."
        iii_dev_error "Run './iii-dev container up' or start the workspace devcontainer in VS Code."
        return 1
    fi
    if ((${#containers[@]} != 1)); then
        iii_dev_error "Expected one running workspace devcontainer, found ${#containers[@]}:"
        printf '%s\n' "${rows}" >&2
        return 1
    fi
    printf '%s\n' "${containers[0]}"
}

iii_dev_exec() {
    local tty_mode="$1"
    shift
    local container_id
    local container_shell
    local -a docker_args=(exec --user "${III_DEV_CONTAINER_USER}" --workdir "${III_DEV_CONTAINER_WORKSPACE}")

    container_id="$(iii_dev_container_id)" || return
    case "${tty_mode}" in
        never)
            ;;
        interactive)
            if [[ ! -t 0 || ! -t 1 ]]; then
                iii_dev_die "This command requires an interactive terminal."
                return
            fi
            docker_args+=(-it)
            ;;
        *)
            iii_dev_die "Invalid internal TTY mode: ${tty_mode}"
            return
            ;;
    esac

    # Expansion is intentionally deferred to the bash process in the container.
    # shellcheck disable=SC2016
    container_shell='set -eo pipefail; workspace="$1"; shift; set +u; source "${workspace}/setup/setup_dev.bash" >/dev/null; set -u; exec "$@"'
    "${III_DEV_DOCKER_BIN}" "${docker_args[@]}" "${container_id}" \
        bash -lc "${container_shell}" \
        iii-dev "${III_DEV_CONTAINER_WORKSPACE}" "$@"
}

# A devcontainer shares the workspace with occasional root-owned maintenance and
# CI commands.  Root-owned generated files make the normal ``iii`` user fail
# late in a boot-time incremental build.  Repair only generated trees and only
# entries owned by root; source and user-owned artifacts are never touched.
iii_dev_repair_generated_ownership() {
    local container_id
    local repair_shell

    container_id="$(iii_dev_container_id)" || return
    repair_shell='set -eu; workspace="$1"; target_user="$2"; target_group="$(id -gn "$target_user")"; for root in build install log; do path="$workspace/$root"; [ -d "$path" ] || continue; find "$path" -xdev -uid 0 -exec chown "$target_user:$target_group" -- {} +; done'
    "${III_DEV_DOCKER_BIN}" exec \
        --user root \
        --workdir "${III_DEV_CONTAINER_WORKSPACE}" \
        "${container_id}" \
        bash -lc "${repair_shell}" \
        iii-dev-repair-generated-ownership \
        "${III_DEV_CONTAINER_WORKSPACE}" \
        "${III_DEV_CONTAINER_USER}"
}

iii_dev_container_status() {
    local running all

    iii_dev_require_docker || return
    running="$(iii_dev_running_containers)" || return
    if [[ -n "${running}" ]]; then
        printf 'Workspace devcontainer: running\n%s\n' "${running}"
        return 0
    fi

    all="$(iii_dev_all_containers)" || return
    if [[ -n "${all}" ]]; then
        printf 'Workspace devcontainer: stopped\n%s\n' "${all}"
    else
        printf 'Workspace devcontainer: not created\n'
    fi
    return 1
}

iii_dev_host_has_nvidia_container_support() {
    "${III_DEV_DOCKER_BIN}" info --format '{{json .}}' 2>/dev/null | grep -qi nvidia
}

# devcontainer.json requests the NVIDIA container runtime. On a host without it
# (integrated Intel/AMD graphics) `docker run --gpus all` is refused, so render
# through Mesa instead: drop the NVIDIA request and pass the host DRM devices
# together with the groups that own them.
iii_dev_write_mesa_devcontainer_config() {
    local output="$1"
    local device gid
    local run_args=""
    local -A seen_gids=()

    if [[ -d /dev/dri ]]; then
        run_args+='        "--device", "/dev/dri",\n'
        for device in /dev/dri/renderD* /dev/dri/card*; do
            [[ -e "${device}" ]] || continue
            gid="$(stat -c '%g' "${device}")" || return
            [[ -z "${seen_gids[${gid}]:-}" ]] || continue
            seen_gids["${gid}"]=1
            run_args+="        \"--group-add\", \"${gid}\",\n"
        done
    fi

    sed -E \
        -e '/"(NVIDIA_VISIBLE_DEVICES|NVIDIA_DRIVER_CAPABILITIES|__GLX_VENDOR_LIBRARY_NAME)"[[:space:]]*:/d' \
        -e "s|^[[:space:]]*\"--gpus\",[[:space:]]*\"all\",[[:space:]]*\$|${run_args%\\n}|" \
        "${III_DEV_WORKSPACE_ROOT}/.devcontainer/devcontainer.json" > "${output}" || return
    if grep -q -- '--gpus\|NVIDIA\|nvidia' "${output}"; then
        iii_dev_die "Could not derive a Mesa devcontainer configuration from .devcontainer/devcontainer.json."
        return 1
    fi
}

# A stopped devcontainer keeps the bind mount of the X authority file it was
# created with. Wayland sessions name that file per login
# (/run/user/<uid>/.mutter-Xwaylandauth.<random>), so after a re-login or reboot
# the source is gone and Docker refuses to start the container. Put the current
# session's X authority at the recorded path; the container's XAUTHORITY
# points there, so X clients inside it authenticate against the current
# display. Recreating the container instead would lose its post-create setup.
iii_dev_restore_x_authority_mounts() {
    local rows container_id _name _status details line xauthority
    local -A bind_sources=()

    rows="$(iii_dev_all_containers)" || return
    while IFS=$'\t' read -r container_id _name _status; do
        [[ -n "${container_id}" ]] || continue
        details="$("${III_DEV_DOCKER_BIN}" inspect --format \
            '{{range .Config.Env}}env {{.}}{{"\n"}}{{end}}{{range .Mounts}}{{if eq .Type "bind"}}bind {{.Source}}{{"\n"}}{{end}}{{end}}' \
            "${container_id}")" || continue
        xauthority=""
        bind_sources=()
        while IFS= read -r line; do
            case "${line}" in
                "env XAUTHORITY="*) xauthority="${line#env XAUTHORITY=}" ;;
                "bind "*) bind_sources["${line#bind }"]=1 ;;
            esac
        done <<< "${details}"
        [[ -n "${xauthority}" && -n "${bind_sources[${xauthority}]:-}" ]] || continue
        [[ ! -e "${xauthority}" ]] || continue
        if [[ ! -d "$(dirname -- "${xauthority}")" ]]; then
            iii_dev_error "Devcontainer ${container_id} mounts ${xauthority}, whose directory no longer exists; Docker will refuse to start it."
            continue
        fi
        if [[ -n "${XAUTHORITY:-}" && -r "${XAUTHORITY}" ]]; then
            install -m 600 -- "${XAUTHORITY}" "${xauthority}" || return
            printf 'Restored the X authority mount %s from this session (%s).\n' "${xauthority}" "${XAUTHORITY}"
        else
            install -m 600 /dev/null "${xauthority}" || return
            printf 'Created an empty X authority file at %s so the devcontainer can start (no X authority in this session).\n' "${xauthority}"
        fi
    done <<< "${rows}"
}

iii_dev_container_up() {
    local command_name="${III_DEV_DEVCONTAINER_BIN:-devcontainer}"
    local -a devcontainer_command=()
    local -a devcontainer_args=()
    local container_id=""
    local mesa_config=""
    local up_rc=0

    iii_dev_require_docker || return
    if [[ -n "$(iii_dev_running_containers)" ]]; then
        container_id="$(iii_dev_container_id)" || return
        if ! "${III_DEV_DOCKER_BIN}" exec --user "${III_DEV_CONTAINER_USER}" \
            "${container_id}" test -f /run/lock/iii-dev-post-start.ready; then
            printf 'Workspace devcontainer is running; completing interrupted post-start setup.\n'
            "${III_DEV_DOCKER_BIN}" exec --user "${III_DEV_CONTAINER_USER}" \
                --workdir "${III_DEV_CONTAINER_WORKSPACE}" "${container_id}" \
                bash .devcontainer/post_start.sh --if-needed || return
        fi
        iii_dev_container_status
        return 0
    fi

    if command -v "${command_name}" >/dev/null 2>&1; then
        devcontainer_command=("${command_name}")
    elif command -v npx >/dev/null 2>&1; then
        printf 'Dev Container CLI is not installed; running it through npx.\n'
        devcontainer_command=(npx --yes @devcontainers/cli)
    else
        iii_dev_error "The Dev Container CLI is required to create or resume the container safely."
        iii_dev_error "Install @devcontainers/cli, or start this workspace through VS Code once."
        return 1
    fi

    iii_dev_restore_x_authority_mounts || return

    devcontainer_args=(up --workspace-folder "${III_DEV_WORKSPACE_ROOT}")
    if ! iii_dev_host_has_nvidia_container_support; then
        printf 'No NVIDIA container runtime on this host; starting the devcontainer with Mesa rendering.\n'
        mesa_config="$(mktemp --suffix=.devcontainer.json)" || return
        iii_dev_write_mesa_devcontainer_config "${mesa_config}" || { rm -f "${mesa_config}"; return 1; }
        devcontainer_args+=(--override-config "${mesa_config}")
    fi
    "${devcontainer_command[@]}" "${devcontainer_args[@]}" || up_rc=$?
    [[ -z "${mesa_config}" ]] || rm -f "${mesa_config}"
    [[ "${up_rc}" -eq 0 ]] || return "${up_rc}"
    container_id="$(iii_dev_container_id)" || return
    "${III_DEV_DOCKER_BIN}" exec --user "${III_DEV_CONTAINER_USER}" \
        "${container_id}" test -f /run/lock/iii-dev-post-start.ready || {
        iii_dev_error "The devcontainer started, but its post-start setup did not complete."
        return 1
    }
    iii_dev_container_status
}

iii_dev_container_down() {
    local rows container_id
    local -a containers=()

    iii_dev_require_docker || return
    rows="$(iii_dev_running_containers)" || return
    while IFS=$'\t' read -r container_id _container_name; do
        [[ -n "${container_id}" ]] && containers+=("${container_id}")
    done <<< "${rows}"

    if ((${#containers[@]} == 0)); then
        printf 'Workspace devcontainer is already stopped.\n'
        return 0
    fi
    if ((${#containers[@]} != 1)); then
        iii_dev_error "Expected one running workspace devcontainer, found ${#containers[@]}:"
        printf '%s\n' "${rows}" >&2
        return 1
    fi

    container_id="${containers[0]}"
    printf 'Stopping workspace devcontainer %s...\n' "${container_id}"
    "${III_DEV_DOCKER_BIN}" stop --time 20 "${container_id}" >/dev/null || {
        iii_dev_error "Failed to stop workspace devcontainer ${container_id}."
        return 1
    }
    rows="$(iii_dev_running_containers)" || return
    if [[ -n "${rows}" ]]; then
        iii_dev_error "Workspace devcontainer is still running after stop:"
        printf '%s\n' "${rows}" >&2
        return 1
    fi
    printf 'Workspace devcontainer stopped.\n'
}
