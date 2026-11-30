{ pkgs, ai-mirror, browser-launcher, plugin }:

let
  fixtureQml = pkgs.runCommand "ai-mirror-browser-fixture-qml" { } ''
    cp -r ${./qml} "$out"
    chmod u+w "$out"
    ln -s ${plugin} "$out/plugin"
  '';
in
pkgs.testers.runNixOSTest {
  name = "ai-mirror-browser";
  globalTimeout = 160;

  nodes.fixture = { lib, ... }: {
    virtualisation = {
      memorySize = 2048;
      cores = 2;
      graphics = false;
      vlans = [ ];
      qemu.networkingOptions = lib.mkForce [ "-nic none" ];
      qemu.options = [ "-vga none" "-device virtio-gpu-pci" ];
      useHostCerts = false;
    };
    networking.useDHCP = lib.mkForce false;
    boot.kernelModules = [ "virtio_gpu" ];
    hardware.graphics.enable = true;
    users.users.fixture = {
      isNormalUser = true;
      extraGroups = [ "seat" "video" "render" ];
    };
    services.seatd.enable = true;
    systemd.services.seatd.environment.SEATD_VTBOUND = "0";
    fonts.packages = [ pkgs.dejavu_fonts ];
    environment.systemPackages = [ ai-mirror browser-launcher pkgs.hyprland pkgs.python3 pkgs.jq pkgs.quickshell ];
    environment.etc."browser-fixture/hyprland.lua".source = ./hyprland.lua;
    environment.etc."browser-fixture/scenario.py".source = ./scenario.py;
    environment.etc."browser-fixture/qml".source = fixtureQml;

    systemd.services.fixture-desktop = {
      after = [ "seatd.service" "systemd-udev-settle.service" ];
      requires = [ "seatd.service" ];
      environment = {
        HOME = "/run/ai-mirror-browser/home";
        XDG_RUNTIME_DIR = "/run/ai-mirror-browser";
        XDG_CONFIG_HOME = "/run/ai-mirror-browser/config";
        XDG_DATA_HOME = "/run/ai-mirror-browser/data";
        XDG_CACHE_HOME = "/run/ai-mirror-browser/cache";
        XDG_SEAT = "seat0";
        AQ_DRM_DEVICES = "/dev/dri/card0";
        LIBSEAT_BACKEND = "seatd";
        LIBGL_ALWAYS_SOFTWARE = "1";
        XKB_CONFIG_ROOT = "${pkgs.xkeyboard_config}/share/X11/xkb";
      };
      serviceConfig = {
        User = "fixture";
        RuntimeDirectory = "ai-mirror-browser";
        RuntimeDirectoryMode = "0700";
        ProtectSystem = "strict";
        ProtectHome = true;
        NoNewPrivileges = true;
      };
      path = [ pkgs.hyprland pkgs.coreutils ];
      script = ''
        mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME"
        exec Hyprland --config /etc/browser-fixture/hyprland.lua
      '';
    };
  };

  testScript = builtins.readFile ./driver.py;
}
