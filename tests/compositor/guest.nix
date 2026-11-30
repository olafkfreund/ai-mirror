{
  pkgs,
  ai-mirror,
  plugin,
}:

let
  fixtureQml = pkgs.runCommand "ai-mirror-fixture-qml" { } ''
    cp -r ${./qml} "$out"
    chmod u+w "$out"
    ln -s ${plugin} "$out/plugin"
  '';
in
pkgs.testers.runNixOSTest {
  name = "ai-mirror-compositor";
  globalTimeout = 220;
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
      extraGroups = [
        "seat"
        "video"
        "render"
      ];
    };
    services.seatd.enable = true;
    systemd.services.seatd.environment.SEATD_VTBOUND = "0";

    environment.systemPackages = [
      ai-mirror
      pkgs.grim
      pkgs.jq
      pkgs.hyprland
      pkgs.quickshell
      pkgs.python3
    ];
    environment.etc."ai-mirror-fixture/layout.lua".source = ./hyprland.lua;
    fonts.packages = [ pkgs.dejavu_fonts ];
    environment.etc."ai-mirror-fixture/qml".source = fixtureQml;
    environment.etc."ai-mirror-fixture/scenario.py".source = ./scenario.py;
    systemd.services.fixture-desktop = {
      after = [
        "seatd.service"
        "systemd-udev-settle.service"
      ];
      requires = [ "seatd.service" ];
      environment = {
        HOME = "/run/ai-mirror-fixture/home";
        XCURSOR_PATH = "${pkgs.adwaita-icon-theme}/share/icons";
        XCURSOR_THEME = "Adwaita";
        DBUS_SESSION_BUS_ADDRESS = "unix:path=/run/ai-mirror-fixture/session-bus";
        AQ_DRM_DEVICES = "/dev/dri/card0";
        XDG_RUNTIME_DIR = "/run/ai-mirror-fixture";
        XDG_CONFIG_HOME = "/run/ai-mirror-fixture/config";
        XDG_DATA_HOME = "/run/ai-mirror-fixture/data";
        XDG_CACHE_HOME = "/run/ai-mirror-fixture/cache";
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
        WorkingDirectory = "/run/ai-mirror-fixture";
      };
      path = [
        pkgs.coreutils
        pkgs.dbus
        pkgs.hyprland
        ai-mirror
      ];
      script = ''
        mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME"
        layout=/etc/ai-mirror-fixture/layout.lua
        if [[ -f /run/fixture-layout.lua ]]; then layout=/run/fixture-layout.lua; fi
        Hyprland --verify-config --config "$layout"
        dbus-daemon --session --fork --address="$DBUS_SESSION_BUS_ADDRESS"
        exec Hyprland --config "$layout"
      '';
    };
  };

  testScript = builtins.readFile ./driver.py;
}
