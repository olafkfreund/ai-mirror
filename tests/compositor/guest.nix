{
  pkgs,
  ai-mirror,
  plugin,
  cursor,
  unattendedLauncher,
}:

let
  runtimeDir = "/run/ai-mirror-fixture";
  configHome = "${runtimeDir}/config";
  sshDir = "/run/ai-mirror-fixture-ssh";
  launcher = unattendedLauncher pkgs { inherit ai-mirror configHome runtimeDir; };
  gtkScript = name: script: pkgs.writeShellScriptBin name ''
    export GI_TYPELIB_PATH=${
      pkgs.lib.makeSearchPath "lib/girepository-1.0" [
        pkgs.gtk3
        pkgs.at-spi2-core
        pkgs.gdk-pixbuf
        pkgs.glib.out
        pkgs.pango.out
        pkgs.harfbuzz
        pkgs.cairo
        pkgs.gobject-introspection
      ]
    }
    export GDK_BACKEND=wayland
    if [[ -f /run/fixture-pictures ]]; then
      export XCURSOR_PATH=${pkgs.adwaita-icon-theme}/share/icons:${cursor}/share/icons
    fi
    export PYTHONPATH=${ai-mirror}/lib
    exec ${
      pkgs.python3.withPackages (p: [ p.pygobject3 ])
    }/bin/python3 /etc/ai-mirror-fixture/${script} "$@"
  '';
  formScenario = gtkScript "fixture-form" "scenario.py";
  ordinary = pkgs.writeShellScript "ai-mirror-fixture-mcp" ''
    export XDG_RUNTIME_DIR=${runtimeDir} XDG_CONFIG_HOME=${configHome}
    export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
    export PATH=/run/current-system/sw/bin
    exec ${ai-mirror}/bin/ai-mirror mcp
  '';
  # Model the missing inactivity deadline observed on p620 under the current control lock.
  staleHelper = pkgs.writeScript "ai-mirror-fixture-confirm-3.1.0" ''
    #!${pkgs.python3}/bin/python3 -I
    import json
    import os
    import pwd
    import sys
    from pathlib import Path

    runtime = Path("${runtimeDir}")
    if (os.environ.get("XDG_RUNTIME_DIR") != str(runtime) or runtime.resolve() != runtime
            or runtime.stat().st_mode & 0o777 != 0o700 or runtime.stat().st_uid != os.getuid()
            or pwd.getpwuid(os.getuid()).pw_name != "fixture"
            or os.environ.get("WAYLAND_DISPLAY") != "wayland-1"):
        sys.exit("expected the private fixture desktop")
    args = sys.argv[1:]
    if (len(args) != 9 or args[:2] != ["control", "confirm"] or not args[2]
            or args[3:] != ["--via", "dialog-key", "--key", "65", "--mods", "0"]):
        sys.exit("expected the fixture dialog's A key")

    sys.path.insert(0, "${ai-mirror}/lib")
    from ai_mirror import control

    with control.locked("control"):
        pending = control._load()
        request = pending.get("request") or {}
        if (pending.get("owner") != "pending" or request.get("id") != args[2]
                or "authorization" in request or request.get("expires", 0) <= control.now()
                or pending.get("instance") != os.environ["HYPRLAND_INSTANCE_SIGNATURE"]):
            sys.exit("no matching ordinary fixture request")
        grant = {"owner": "agent", "generation": pending["generation"] + 1,
                 "since": control.stamp(), "enabled_by": "human-confirmed",
                 "request_by": request["by"], "held_by": request["server"],
                 "instance": pending["instance"], "last_input": control.now()}
        control._write(grant)
    print(json.dumps(grant))
  '';
  fixtureQml = pkgs.runCommand "ai-mirror-fixture-qml" { } ''
    cp -r ${./qml} "$out"
    chmod u+w "$out"
    ln -s ${plugin} "$out/plugin"
    mkdir "$out/stale"
    cp -r "$out"/{shell.qml,Commons,Ui} "$out/stale/"
    cp -r ${plugin} "$out/stale/plugin"
    chmod -R u+w "$out/stale/plugin"
    substituteInPlace "$out/stale/plugin/AgentCommand.qml" \
      --replace-fail "${ai-mirror}/bin/ai-mirror" "${staleHelper}"
    ln -s ${staleHelper} "$out/stale/confirmation-helper"
  '';
in
pkgs.testers.runNixOSTest {
  name = "ai-mirror-compositor";
  globalTimeout = 300;
  qemu.forceAccel = true;

  nodes.fixture = { lib, ... }: {
    virtualisation = {
      memorySize = 2048;
      cores = 2;
      graphics = false;
      vlans = [ ];
      qemu.networkingOptions = lib.mkForce [ "-nic none" ];
      qemu.options = [
        "-vga none"
        "-device virtio-gpu-pci"
      ];
      useHostCerts = false;
    };
    networking.useDHCP = lib.mkForce false;
    boot.kernelModules = [ "virtio_gpu" ];
    hardware.graphics.enable = true;

    users.users.fixture = {
      isNormalUser = true;
      # Linux sshd with UsePAM=no rejects a leading ! even for public-key login.
      hashedPassword = "*";
      extraGroups = [
        "seat"
        "video"
        "render"
      ];
    };
    services.seatd.enable = true;
    services.gnome.at-spi2-core.enable = true;
    systemd.services.seatd.environment.SEATD_VTBOUND = "0";

    services.openssh = {
      enable = true;
      openFirewall = false;
      listenAddresses = [
        {
          addr = "127.0.0.1";
          port = 22;
        }
      ];
      hostKeys = [
        {
          path = "${sshDir}/host";
          type = "ed25519";
        }
      ];
      generateHostKeys = false;
      authorizedKeysFiles = lib.mkForce [ "${sshDir}/authorized_keys" ];
      allowSFTP = false;
      settings = {
        AllowUsers = [ "fixture" ];
        UsePAM = false;
        AuthenticationMethods = "publickey";
        PasswordAuthentication = false;
        KbdInteractiveAuthentication = false;
        PermitEmptyPasswords = false;
        PrintMotd = false;
      };
    };
    systemd.services.sshd = {
      serviceConfig.RuntimeDirectory = "ai-mirror-fixture-ssh";
      preStart = ''
        cd ${sshDir}
        for key in host unattended ordinary; do
          ${pkgs.openssh}/bin/ssh-keygen -q -t ed25519 -N "" -f "$key"
        done
        printf '127.0.0.1 %s\n' "$(cat host.pub)" > known_hosts
        printf 'restrict,command="%s" %s\n' \
          ${launcher}/bin/ai-mirror-mcp-unattended "$(cat unattended.pub)" \
          ${ordinary} "$(cat ordinary.pub)" > authorized_keys
        chmod 0644 known_hosts authorized_keys
        chown fixture unattended ordinary
      '';
    };

    environment.systemPackages = [
      ai-mirror
      formScenario
      (gtkScript "fixture-pictures" "pictures.py")
      pkgs.openssh
      pkgs.grim
      pkgs.dbus
      pkgs.jq
      pkgs.hyprland
      pkgs.quickshell
      pkgs.python3
      pkgs.zenity
      pkgs.valgrind
    ];
    environment.etc."ai-mirror-fixture/layout.lua".source = ./hyprland.lua;
    fonts.packages = [ pkgs.dejavu_fonts ];
    environment.etc."ai-mirror-fixture/qml".source = fixtureQml;
    environment.etc."ai-mirror-fixture/scenario.py".source = ./scenario.py;
    environment.etc."ai-mirror-fixture/pictures.py".source = ./pictures.py;
    systemd.services.fixture-desktop = {
      after = [
        "seatd.service"
        "systemd-udev-settle.service"
      ];
      requires = [ "seatd.service" ];
      environment = {
        HOME = "${runtimeDir}/home";
        XCURSOR_PATH = "${pkgs.adwaita-icon-theme}/share/icons";
        XCURSOR_THEME = "Adwaita";
        DBUS_SESSION_BUS_ADDRESS = "unix:path=${runtimeDir}/bus";
        XDG_DATA_DIRS = "/run/current-system/sw/share";
        AQ_DRM_DEVICES = "/dev/dri/card0";
        XDG_RUNTIME_DIR = runtimeDir;
        XDG_CONFIG_HOME = configHome;
        XDG_DATA_HOME = "${runtimeDir}/data";
        XDG_CACHE_HOME = "${runtimeDir}/cache";
        XDG_SEAT = "seat0";
        LIBSEAT_BACKEND = "seatd";
        LIBGL_ALWAYS_SOFTWARE = "1";
        XKB_CONFIG_ROOT = "${pkgs.xkeyboard_config}/share/X11/xkb";
      };
      serviceConfig = {
        User = "fixture";
        RuntimeDirectory = "ai-mirror-fixture";
        RuntimeDirectoryMode = "0700";
        LimitCORE = 0;
        ProtectSystem = "strict";
        ProtectHome = true;
        NoNewPrivileges = true;
        WorkingDirectory = runtimeDir;
      };
      path = [
        pkgs.coreutils
        pkgs.dbus
        pkgs.hyprland
        ai-mirror
      ];
      script = ''
        mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME"
        mkdir -p "$XDG_CONFIG_HOME/ai-mirror"
        touch "$XDG_CONFIG_HOME/ai-mirror/unattended-enabled"
        if [[ -f /run/fixture-pictures ]]; then
          export XCURSOR_PATH="$XCURSOR_PATH:${cursor}/share/icons" XCURSOR_SIZE=32 XCURSOR_THEME=Adwaita
        fi
        layout=/etc/ai-mirror-fixture/layout.lua
        if [[ -f /run/fixture-layout.lua ]]; then layout=/run/fixture-layout.lua; fi
        Hyprland --verify-config --config "$layout"
        # The AT-SPI launcher owns its status on this private bus without a dconf service.
        GSETTINGS_BACKEND=memory dbus-daemon --session --fork --address="$DBUS_SESSION_BUS_ADDRESS"
        exec Hyprland --config "$layout"
      '';
    };
  };

  testScript = builtins.readFile ./driver.py;
}
