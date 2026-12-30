{
  description = "ai-mirror: let an AI agent drive your Hyprland (Nixarchy) desktop, with a kill switch";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      inherit (pkgs) lib;
      version = "5.2.0";
      pythonFor = packages: packages.python3.withPackages (p: [ p.pygobject3 ]);

      # English ships by default. The Home Manager option adds languages per installation.
      tesseractFor = pkgs: languages: pkgs.tesseract.override {
        enableLanguages = lib.unique ([ "eng" ] ++ languages);
      };

      # Everything installable ships the licence it is under, in one place.
      licenceFiles = ''
        install -Dm644 ${./LICENSE} $out/share/doc/ai-mirror/LICENSE
        install -Dm644 ${./NOTICE} $out/share/doc/ai-mirror/NOTICE
      '';

      playbackObserverFor = pkgs: pkgs.stdenv.mkDerivation {
        pname = "ai-mirror-playback-observer";
        inherit version;
        src = ./src/playback-observer;
        nativeBuildInputs = [ pkgs.pkg-config ];
        buildInputs = [ pkgs.pipewire ];
        buildPhase = ''
          $CC -Wall -Wextra -Werror main.c $(pkg-config --cflags --libs libpipewire-0.3) -o ai-mirror-playback-observer
        '';
        installPhase = ''
          install -Dm755 ai-mirror-playback-observer $out/bin/ai-mirror-playback-observer
          ${licenceFiles}
        '';
      };

      # Pinned to a piper-voices commit; speech.voice replaces it.
      defaultVoiceFor = pkgs:
        let
          base = "https://huggingface.co/rhasspy/piper-voices/resolve/496a42ec36e99a5b544de784a102fbbb35b9967d/en/en_US/lessac/medium";
          onnx = pkgs.fetchurl { url = "${base}/en_US-lessac-medium.onnx"; hash = "sha256-Xv4J5pkCGHgnr2RuGm6dJp3udp+Yd9F7FrG0buqvAZ8="; };
          json = pkgs.fetchurl { url = "${base}/en_US-lessac-medium.onnx.json"; hash = "sha256-7+GcQXvtBV8taZCCSMa6ZQ+hNbyGiw5quz2hgdq2kKA="; };
        in
        "${pkgs.runCommand "piper-voice-en_US-lessac-medium" { } ''
          mkdir $out
          cp ${onnx} $out/voice.onnx
          cp ${json} $out/voice.onnx.json
        ''}/voice.onnx";

      # piper reads <voice>.json beside the model, so both go into one directory.
      voiceDir = pkgs: voice:
        assert lib.assertMsg (!(builtins.isPath voice) || builtins.pathExists (voice + ".json"))
          "programs.ai-mirror.speech.voice: ${toString voice}.json must sit beside the voice";
        pkgs.runCommand "piper-voice" { } ''
          mkdir $out
          cp ${voice} $out/voice.onnx
          cp ${voice + ".json"} $out/voice.onnx.json
        '';

      packagesFor = pkgs: languages: enableAudio: enableMicrophone: speechVoice:
        let
          python = pythonFor pkgs;
          tesseract = tesseractFor pkgs languages;

          ai-mirror-input = pkgs.stdenv.mkDerivation {
            pname = "ai-mirror-input";
            inherit version;
            src = ./src/ai_mirror_input;
            nativeBuildInputs = with pkgs; [ pkg-config wayland-scanner ];
            buildInputs = with pkgs; [ wayland libxkbcommon ];
            doCheck = true;
            checkTarget = "check";
            makeFlags = [
              "BUILD=build"
              "WLR_PROTO=${pkgs.wlr-protocols}/share/wlr-protocols/unstable/wlr-virtual-pointer-unstable-v1.xml"
            ];
            installPhase = ''
              install -Dm755 build/ai-mirror-input $out/bin/ai-mirror-input
              ${licenceFiles}
            '';
            meta.license = lib.licenses.mit;
          };

          ai-mirror = pkgs.stdenv.mkDerivation {
            pname = "ai-mirror";
            inherit version;
            src = ./src;
            nativeBuildInputs = [ pkgs.makeWrapper ];
            installPhase = ''
              mkdir -p $out/lib $out/bin
              cp -r ai_mirror $out/lib/
              install -Dm644 ${./AGENTS.md} $out/share/doc/ai-mirror/AGENTS.md
              install -Dm644 ${./docs/usage.md} $out/share/doc/ai-mirror/docs/usage.md
              # Named after the program: everything in bin/ lands in the user's profile.
              ln -s ../share/doc/ai-mirror/AGENTS.md $out/bin/ai-mirror-AGENTS.md
              # hyprctl is deliberately not bundled: it must match the running compositor.
              makeWrapper ${python}/bin/python3 $out/bin/ai-mirror \
                --add-flags "-m ai_mirror" \
                --set PYTHONPATH $out/lib \
                --set AI_MIRROR_HELPER ${ai-mirror-input}/bin/ai-mirror-input \
                --set AI_MIRROR_GIO ${pkgs.glib.bin}/bin/gio \
                --set AI_MIRROR_TESSERACT ${tesseract}/bin/tesseract \
                --set AI_MIRROR_TESSDATA ${tesseract}/share/tessdata \
                --prefix GI_TYPELIB_PATH : ${lib.makeSearchPath "lib/girepository-1.0" [ pkgs.at-spi2-core pkgs.glib.out pkgs.gobject-introspection ]} \
                --prefix PATH : ${lib.makeBinPath [ pkgs.wayland-utils ]} \
                --suffix PATH : ${lib.makeBinPath (with pkgs; [ grim wl-clipboard systemd ])} \
                ${if enableAudio && enableMicrophone then "--set AI_MIRROR_MICROPHONE 1" else "--unset AI_MIRROR_MICROPHONE"} \
                ${if speechVoice == null then "--unset AI_MIRROR_SPEECH --unset AI_MIRROR_PIPER --unset AI_MIRROR_PIPER_VOICE" else
                  "--set AI_MIRROR_SPEECH 1 --set AI_MIRROR_PIPER ${pkgs.piper-tts}/bin/piper"
                  + " --set AI_MIRROR_PIPER_VOICE ${voiceDir pkgs speechVoice}/voice.onnx"
                  + " --prefix PATH : ${lib.makeBinPath [ pkgs.pipewire ]}"} \
                ${if enableAudio then ''
                  --set AI_MIRROR_AUDIO 1 \
                  --set AI_MIRROR_PLAYBACK_OBSERVER ${playbackObserverFor pkgs}/bin/ai-mirror-playback-observer \
                  --prefix PATH : ${lib.makeBinPath [ pkgs.pipewire pkgs.coreutils ]}
                '' else "--unset AI_MIRROR_AUDIO"}
              makeWrapper ${python}/bin/python3 $out/libexec/ai-mirror-browser \
                --add-flags "-m ai_mirror.browser" --set PYTHONPATH $out/lib
              makeWrapper ${python}/bin/python3 $out/libexec/ai-mirror-cursor \
                --add-flags "-m ai_mirror.cursor" --set PYTHONPATH $out/lib
              makeWrapper ${python}/bin/python3 $out/libexec/ai-mirror-seed \
                --add-flags "-m ai_mirror.seed" --set PYTHONPATH $out/lib \
                --prefix GI_TYPELIB_PATH : ${lib.makeSearchPath "lib/girepository-1.0" [ pkgs.libsecret pkgs.glib.out pkgs.gobject-introspection ]}
              ${licenceFiles}
            '';
            meta = { mainProgram = "ai-mirror"; license = lib.licenses.mit; };
          };

          # A plain directory (no symlinks inside) so omarchy-plugin-validate accepts it.
          plugin = pkgs.runCommand "ai-mirror-plugin-${version}" { } ''
            cp -r ${./plugin} $out
            chmod -R u+w $out
            substituteInPlace $out/AgentCommand.qml --replace-fail "@ai-mirror@" "${ai-mirror}/bin/ai-mirror"
            substituteInPlace $out/AgentOverlay.qml --replace-fail "@ai-mirror-cursor@" "${ai-mirror}/libexec/ai-mirror-cursor"
            ${licenceFiles}
          '';

          ai-mirror-overlay = pkgs.runCommand "ai-mirror-overlay-${version}" { nativeBuildInputs = [ pkgs.makeWrapper ]; } ''
            config=$out/share/ai-mirror
            mkdir -p "$config" $out/bin
            cp ${plugin}/{Standalone.qml,AgentOverlay.qml,AgentConfirmDialog.qml,AgentAppearance.qml,AgentCommand.qml,StateFile.qml,ConfirmKeys.js,PreviewView.qml,PreviewRule.js} "$config"
            makeWrapper ${lib.getExe pkgs.quickshell} $out/bin/ai-mirror-overlay \
              --add-flags "--no-duplicate --path $config/Standalone.qml"
            ${licenceFiles}
          '';

          # No Inherits: measured on Hyprland 0.56, an inherited theme's shapes win over ours (#78).
          cursor = pkgs.runCommand "ai-mirror-cursor-${version}" { nativeBuildInputs = [ pkgs.xcursorgen ]; } ''
            t=$out/share/icons/ai-mirror-agent
            mkdir -p $t/cursors
            printf '[Icon Theme]\nName=ai-mirror-agent\nComment=ai-mirror: an agent controls this desktop\n' > $t/index.theme
            cd ${./cursor}
            xcursorgen arrow.cfg $t/cursors/default
            xcursorgen hand.cfg $t/cursors/pointer
            xcursorgen text.cfg $t/cursors/text
            cd $t/cursors
            for n in hand1 hand2 pointing_hand; do ln -s pointer $n; done
            for n in xterm ibeam vertical-text; do ln -s text $n; done
            for n in left_ptr arrow top_left_arrow context-menu help progress wait watch left_ptr_watch \
                     crosshair cell move all-scroll grab grabbing fleur not-allowed no-drop alias copy \
                     col-resize row-resize n-resize e-resize s-resize w-resize ne-resize nw-resize \
                     se-resize sw-resize ew-resize ns-resize nesw-resize nwse-resize zoom-in zoom-out; do
              ln -s default $n
            done
            ${licenceFiles}
          '';

        in
        {
          inherit ai-mirror-input ai-mirror ai-mirror-overlay plugin cursor;
          default = ai-mirror;
        };

      python = pythonFor pkgs;
      tesseract = tesseractFor pkgs [ ];
      inherit (self.packages.${system}) ai-mirror-input ai-mirror ai-mirror-overlay plugin cursor;
      browserLauncher = pkgs: ai-mirror:
        let
          browser-native = pkgs.writeShellApplication {
            name = "ai-mirror-browser-native";
            text = ''
              exec ${ai-mirror}/libexec/ai-mirror-browser native "$@"
            '';
          };
          browser-manifest = pkgs.replaceVars ./browser/native-host.json {
            native = lib.getExe browser-native;
          };
          browser-extension = pkgs.runCommand "ai-mirror-browser-extension" { } ''
            mkdir -p "$out"
            cp ${./browser/manifest.json} "$out/manifest.json"
            cp ${./browser/worker.js} "$out/worker.js"
            cp ${./browser/viewport.js} "$out/viewport.js"
          '';
          browser-launcher = pkgs.writeShellApplication {
            name = "ai-mirror-browser";
            text = ''
              export AI_MIRROR_BROWSER_MANIFEST=${browser-manifest}
              export AI_MIRROR_BROWSER_EXTENSION=${browser-extension}
              export AI_MIRROR_CHROMIUM=${lib.getExe pkgs.chromium}
              export AI_MIRROR_CHROMIUM_EXE=${pkgs.chromium.browser}/libexec/chromium/chromium
              exec ${ai-mirror}/libexec/ai-mirror-browser "$@"
            '';
          };
        in browser-launcher;

      browser-launcher = browserLauncher pkgs ai-mirror;
      browser-reader-test = import ./tests/browser/guest.nix { inherit pkgs ai-mirror browser-launcher plugin; };
      browser-reader-check = pkgs.writeShellApplication {
        name = "browser-reader-check";
        inheritPath = false;
        runtimeInputs = [ pkgs.coreutils ];
        text = ''
          if [[ $# != 1 || ( "$1" != "--prove-binding" && "$1" != "--bridge" ) ]]; then
            echo "usage: browser-reader-check --prove-binding|--bridge" >&2
            exit 2
          fi
          work=$(mktemp -d)
          trap 'rm -r -- "$work"' EXIT
          cd "$work"
          env -i PATH="$PATH" HOME="$work" TMPDIR="$work" ${lib.getExe browser-reader-test.driver} -o "$work"
        '';
      };

      unattendedPolicy = "ai-mirror/unattended-enabled";
      unattendedLauncher = pkgs: { ai-mirror, configHome, runtimeDir ? null }:
        pkgs.writeShellApplication {
          name = "ai-mirror-mcp-unattended";
          inheritPath = false;
          text = ''
            export PATH=/run/current-system/sw/bin:/run/wrappers/bin
            unset DISPLAY HYPRLAND_INSTANCE_SIGNATURE WAYLAND_DISPLAY WAYLAND_SOCKET
            unset DBUS_SYSTEM_BUS_ADDRESS DBUS_STARTER_ADDRESS DBUS_STARTER_BUS_TYPE AT_SPI_BUS_ADDRESS
            export XDG_RUNTIME_DIR=${
              if runtimeDir == null then ''"/run/user/$EUID"'' else lib.escapeShellArg runtimeDir
            }
            export XDG_CONFIG_HOME=${lib.escapeShellArg configHome}
            export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
            exec ${ai-mirror}/bin/ai-mirror _mcp-unattended "$XDG_CONFIG_HOME/${unattendedPolicy}"
          '';
        };

      compositor-test = import ./tests/compositor/guest.nix { inherit pkgs ai-mirror plugin cursor unattendedLauncher; };
      compositor-check = pkgs.writeShellApplication {
        name = "compositor-check";
        inheritPath = false;
        runtimeInputs = [ pkgs.coreutils ];
        text = ''
          for var in DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET HYPRLAND_INSTANCE_SIGNATURE \
                     DBUS_SESSION_BUS_ADDRESS DBUS_SYSTEM_BUS_ADDRESS AT_SPI_BUS_ADDRESS; do
            if [[ -v $var ]]; then
              echo "compositor-check: inherited desktop credential $var" >&2
              exit 1
            fi
          done
          if [[ ! -c /dev/kvm || ! -r /dev/kvm || ! -w /dev/kvm ]]; then
            echo "compositor-check: KVM is required. Enable hardware or nested virtualization and grant this user read/write access to /dev/kvm." >&2
            exit 1
          fi
          mode=0
          layout=
          shell=
          diagnostics=
          pictures=
          while [[ $# != 0 ]]; do
            case "$1" in
              --check-isolation) mode=1; shift ;;
              --preflight) mode=preflight; shift ;;
              --layout)
                [[ $# -gt 1 && -f $2 ]] || { echo "--layout needs a Lua file" >&2; exit 2; }
                layout=$(realpath -- "$2")
                shift 2 ;;
              --shell)
                [[ $# -gt 1 && $2 =~ ^[A-Za-z0-9_-]+\.qml$ ]] || { echo "--shell needs a packaged QML entry" >&2; exit 2; }
                shell=$2
                shift 2 ;;
              --diagnostics)
                [[ $# -gt 1 && -d $2 ]] || { echo "--diagnostics needs an existing directory" >&2; exit 2; }
                diagnostics=$(realpath -- "$2")
                shift 2 ;;
              --pictures)
                [[ $# -gt 1 && -d $2 ]] || { echo "--pictures needs an existing directory" >&2; exit 2; }
                pictures=$(realpath -- "$2")
                mode=1
                shell=Standalone.qml
                layout=${pkgs.runCommand "ai-mirror-pictures.lua" { } ''
                  sed -e 's/mode = "800x600@60", position = "0x0"/mode = "1280x720@60", position = "0x0"/' \
                      -e 's/disable_splash_rendering = true/&, background_color = "rgb(2b3a4d)"/' \
                      ${./tests/compositor/hyprland.lua} > $out
                ''}
                shift 2 ;;
              *)
                echo "usage: compositor-check [--preflight|--check-isolation] [--layout FILE] [--shell ENTRY.qml] [--diagnostics DIR] [--pictures DIR]" >&2
                exit 2 ;;
            esac
          done
          work=$(mktemp -d -p /tmp ai-mirror-vm.XXXXXX)
          trap 'rm -r -- "$work"' EXIT
          private_runtime() {
            [[ -d $work && ! -L $work && $(stat -c '%a:%u' -- "$work") == "700:$EUID" ]]
          }
          private_runtime || { echo "fixture runtime is not private" >&2; exit 1; }
          if [[ $mode == preflight ]]; then
            chmod 0755 "$work"
            if private_runtime; then
              echo "preflight accepted an invalid runtime" >&2
              exit 1
            fi
            echo "Isolation preflight passed without starting a VM."
            exit 0
          fi
          cd "$work"
          if [[ -n $layout ]]; then
            cp -- "$layout" "$work/layout.lua"
            chmod 0644 "$work/layout.lua"
            layout="$work/layout.lua"
          fi
          result=0
          env -i PATH="$PATH" HOME="$work" TMPDIR="$work" AI_MIRROR_ISOLATION_ONLY="$mode" \
            AI_MIRROR_FIXTURE_LAYOUT="$layout" AI_MIRROR_FIXTURE_SHELL="$shell" \
            AI_MIRROR_PICTURES="''${pictures:+1}" \
            ${lib.getExe compositor-test.driver} -o "$work" || result=$?
          if [[ $result != 0 && -n $diagnostics && -f $work/failure.png ]]; then
            cp -- "$work/failure.png" "$diagnostics/failure.png"
          fi
          if [[ $result == 0 && -n $pictures ]]; then
            cp -- "$work"/pictures/new-*.png "$pictures/"
            { echo "ai-mirror ${version} ${self.rev or self.dirtyRev or "unknown"}, compositor-check guest"
              cd "$work/pictures" && for picture in new-*.png; do
                echo "$picture $(od -An -j16 -N8 -tu4 --endian=big "$picture" | tr -s ' ' | cut -d ' ' -f 2- | tr ' ' x) px, $(stat -c %s "$picture") bytes"
              done; } > "$pictures/SOURCE"
          fi
          exit "$result"
        '';
      };

    in
    {
      packages = lib.genAttrs [ "x86_64-linux" "aarch64-linux" ] (
        target:
        let targetPkgs = nixpkgs.legacyPackages.${target};
        in packagesFor targetPkgs [ ] false false null // {
          ai-mirror-with-audio = (packagesFor targetPkgs [ ] true false null).ai-mirror;
          ai-mirror-with-speech = (packagesFor targetPkgs [ ] false false (defaultVoiceFor targetPkgs)).ai-mirror;
        } // lib.optionalAttrs (target == system) { inherit compositor-check browser-reader-check; }
      );

      homeManagerModules.default = { config, options, pkgs, ... }:
        let
          cfg = config.programs.ai-mirror;
          targetPkgs = nixpkgs.legacyPackages.${pkgs.stdenv.hostPlatform.system};
          speechVoice = if !cfg.speech.enable then null else if cfg.speech.voice != null then cfg.speech.voice else defaultVoiceFor targetPkgs;
          inherit (packagesFor targetPkgs cfg.ocr.languages cfg.audio.enable cfg.audio.microphone.enable speechVoice) ai-mirror ai-mirror-overlay plugin cursor;
          hasNixarchy = options ? programs.nixarchy.plugins;
          integration =
            if cfg.integration == "auto" then
              (if hasNixarchy then "nixarchy" else "hyprland")
            else
              cfg.integration;
        in {
          options.programs.ai-mirror = {
            enable = lib.mkEnableOption "ai-mirror agent desktop control";
            integration = lib.mkOption {
              type = lib.types.enum [ "auto" "nixarchy" "hyprland" ];
              default = "auto";
              description = "Desktop integration. Auto selects Nixarchy when its plugin option exists.";
            };
            killSwitch = lib.mkOption {
              type = lib.types.str;
              default = "SUPER + SHIFT + ESCAPE";
              description = "Hyprland key combo that revokes agent control and releases held keys.";
            };
            preview.key = lib.mkOption {
              type = lib.types.nullOr lib.types.str;
              default = "SUPER + SHIFT + P";  # Lua hl.bind syntax, like killSwitch
              description = "Hyprland key combo that toggles the live preview, or null to disable.";
            };
            browser.enable = lib.mkEnableOption "the ai-mirror reader for a dedicated Chromium profile";
            remote.unattended.enable = lib.mkEnableOption "the dedicated ai-mirror MCP launcher for owner-armed unattended control";
            audio.enable = lib.mkEnableOption "consent-gated MCP desktop playback capture";
            audio.microphone.enable = lib.mkEnableOption "consent-gated MCP microphone capture; it records the room";
            speech.enable = lib.mkEnableOption "local text-to-speech for agents holding control";
            speech.voice = lib.mkOption {
              type = lib.types.nullOr lib.types.path;
              default = null;
              description = "Piper .onnx voice; its .onnx.json must sit beside it. null uses en_US-lessac-medium.";
            };
            testDesktop = {
              enable = lib.mkEnableOption "copying a short list of your logins into nixarchy's logged-in test desktop (`nixarchy-clone`)";
              chromeProfile = lib.mkOption {
                type = lib.types.strMatching "Default|Profile [0-9]{1,3}";
                default = "Default";
                example = "Profile 2";
                description = "Directory name of the Chrome profile whose login is copied.";
              };
              extraLogins = lib.mkOption {
                type = lib.types.listOf (lib.types.enum [ "aws" "azure" "kube" "docker" ]);
                default = [ ];
                description = "Logins copied besides Chrome, GitHub, GitLab, Claude, Codex and agy.";
              };
            };
            a11y.enable = lib.mkOption {
              type = lib.types.bool;
              default = true;
              description = "Expose GTK/Qt accessibility so agents can use a11y_tree/a11y_find/a11y_act.";
            };
            ocr.languages = lib.mkOption {
              type = lib.types.listOf (lib.types.addCheck lib.types.str
                (language: language != "osd" && builtins.match "[A-Za-z0-9][A-Za-z0-9_-]{0,39}" language != null));
              default = [ "eng" ];
              example = [ "eng" "deu" ];
              description = "Installed Tesseract OCR languages. English is always included.";
            };
          };

          config = lib.mkIf cfg.enable (lib.mkMerge [
            {
              home.packages = [ ai-mirror ];
              home.file.".local/share/icons/ai-mirror-agent".source = "${cursor}/share/icons/ai-mirror-agent";
              assertions = [{
                assertion = !cfg.audio.microphone.enable || cfg.audio.enable;
                message = "programs.ai-mirror.audio.microphone.enable requires programs.ai-mirror.audio.enable.";
              } {
                assertion = integration != "nixarchy" || hasNixarchy;
                message = "programs.ai-mirror.integration = nixarchy requires programs.nixarchy.plugins.";
              }];
            }
            (lib.mkIf cfg.browser.enable {
              home.packages = [ (browserLauncher targetPkgs ai-mirror) ];
              xdg.configFile."ai-mirror/browser-enabled".text = "1\n";
            })
            (lib.mkIf cfg.testDesktop.enable {
              xdg.configFile."ai-mirror/test-desktop.json".text =
                builtins.toJSON { inherit (cfg.testDesktop) chromeProfile extraLogins; };
            })
            (lib.mkIf cfg.remote.unattended.enable {
              home.packages = [ (unattendedLauncher targetPkgs {
                inherit ai-mirror;
                inherit (config.xdg) configHome;
              }) ];
              xdg.configFile.${unattendedPolicy}.text = "1\n";
            })
            (lib.mkIf cfg.a11y.enable {
              home.sessionVariables = {
                QT_LINUX_ACCESSIBILITY_ALWAYS_ON = "1";
                GTK_MODULES = "gail:atk-bridge";
                NO_AT_BRIDGE = "0";
              };
              dconf.settings."org/gnome/desktop/interface".toolkit-accessibility = true;
            })
            (lib.optionalAttrs hasNixarchy (lib.mkIf (integration == "nixarchy") {
              programs.nixarchy.plugins.ai-mirror.src = plugin;
              xdg.configFile."hypr/ai-mirror-binds.lua".text = ''
                -- Generated by programs.ai-mirror; edits are overwritten on rebuild.
                o.bind(${builtins.toJSON cfg.killSwitch}, "ai-mirror: stop agent control", "${ai-mirror}/bin/ai-mirror control off")
              '' + lib.optionalString (cfg.preview.key != null) ''
                o.bind(${builtins.toJSON cfg.preview.key}, "ai-mirror: toggle live preview", "${ai-mirror}/bin/ai-mirror preview toggle")
              '';
            }))
            (lib.mkIf (integration == "hyprland") {
              home.packages = [ ai-mirror-overlay ];
              home.sessionVariables.AI_MIRROR_KILL_SWITCH = cfg.killSwitch;
              xdg.configFile."hypr/ai-mirror-binds.lua".text = ''
                -- Generated by programs.ai-mirror; edits are overwritten on rebuild.
                hl.bind(${builtins.toJSON cfg.killSwitch}, hl.dsp.exec_cmd("${ai-mirror}/bin/ai-mirror control off"), { locked = true })
              '' + lib.optionalString (cfg.preview.key != null) ''
                hl.bind(${builtins.toJSON cfg.preview.key}, hl.dsp.exec_cmd("${ai-mirror}/bin/ai-mirror preview toggle"))
              '' + ''
                hl.on("hyprland.start", function()
                  hl.exec_cmd(${builtins.toJSON "AI_MIRROR_KILL_SWITCH=${lib.escapeShellArg cfg.killSwitch} ${ai-mirror-overlay}/bin/ai-mirror-overlay"})
                end)
              '';
            })
          ]);
        };

      checks.${system} = {
        browser-reader = browser-reader-test;
        unittest = pkgs.runCommand "ai-mirror-unittest" { nativeBuildInputs = [ python ]; } ''
          cp -r ${./.} src && chmod -R u+w src && cd src
          patchShebangs bin
          XDG_RUNTIME_DIR=$TMPDIR python3 -m unittest discover -s tests -v
          touch $out
        '';
        playback = pkgs.runCommand "ai-mirror-playback-check" {
          nativeBuildInputs = [ python pkgs.dbus pkgs.jq pkgs.pipewire pkgs.wireplumber ];
          AI_MIRROR_PLAYBACK_OBSERVER = "${playbackObserverFor pkgs}/bin/ai-mirror-playback-observer";
        } ''
          cd ${./.}
          bash tests/check_playback.sh
          touch $out
        '';
        # The real libatspi against applications that stall or answer wrongly, on a private bus (#172).
        atspi-failures = pkgs.runCommand "ai-mirror-atspi-failures" {
          nativeBuildInputs = [ python pkgs.dbus ];
          GI_TYPELIB_PATH = lib.makeSearchPath "lib/girepository-1.0" [ pkgs.at-spi2-core pkgs.glib.out pkgs.gobject-introspection ];
          DBUS_SESSION_CONFIG = "${pkgs.dbus}/share/dbus-1/session.conf";
        } ''
          cd ${./.}
          bash tests/check_atspi_failures.sh
          touch $out
        '';
        confirm-keys = pkgs.runCommand "ai-mirror-confirm-keys" { nativeBuildInputs = [ pkgs.nodejs ]; } ''
          cd ${./.}
          node --test tests/test_confirm_keys.mjs tests/test_preview_rule.mjs
          touch $out
        '';
        state-file = pkgs.runCommand "ai-mirror-state-file" { nativeBuildInputs = [ pkgs.python3 pkgs.quickshell ]; } ''
          python3 ${./tests/check_state_file.py} ${plugin}/StateFile.qml
          touch $out
        '';

        overlay-load = pkgs.runCommand "ai-mirror-overlay-load" {
          nativeBuildInputs = [ pkgs.sway-unwrapped ];
        } ''
          unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET HYPRLAND_INSTANCE_SIGNATURE
          export XDG_RUNTIME_DIR="$TMPDIR/runtime"
          install -dm700 "$XDG_RUNTIME_DIR"
          # PanelWindow has no offscreen backend. Give the packaged overlay a private Wayland output.
          WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 \
            sway --config /dev/null >sway.log 2>&1 &
          compositor=$!
          trap 'kill "$compositor" 2>/dev/null || true' EXIT
          for i in $(seq 1 50); do
            for socket in "$XDG_RUNTIME_DIR"/wayland-*; do
              if [ -S "$socket" ]; then
                export WAYLAND_DISPLAY="''${socket##*/}"
                break 2
              fi
            done
            kill -0 "$compositor" 2>/dev/null || break
            sleep 0.1
          done
          if [ -z "''${WAYLAND_DISPLAY:-}" ]; then cat sway.log; exit 1; fi

          status=0
          QT_QPA_PLATFORM=wayland QT_QUICK_BACKEND=software \
            timeout --kill-after=1s 3s ${ai-mirror-overlay}/bin/ai-mirror-overlay >overlay.log 2>&1 || status=$?
          cat overlay.log
          test "$status" -eq 124
          grep -Fq 'Configuration Loaded' overlay.log
          # Software Qt has no GL context for DMA-BUF and uses shared-memory buffers.
          if grep -vF 'quickshell.wayland.buffer.dmabuf: Failed to query render formats: No GL context.' overlay.log \
            | grep -Eq '(^|[[:space:]])(ERROR|CRITICAL)([[:space:]]|:)|[.]qml:[0-9]+|unresolvable import'; then
            exit 1
          fi
          touch "$out"
        '';
        # Every output someone can install carries the licence it ships under.
        licence = pkgs.runCommand "ai-mirror-licence-check" { } ''
          for installed in ${ai-mirror} ${ai-mirror-input} ${ai-mirror-overlay} ${plugin} ${cursor}; do
            test -s $installed/share/doc/ai-mirror/LICENSE || { echo "no LICENSE in $installed"; exit 1; }
            test -s $installed/share/doc/ai-mirror/NOTICE || { echo "no NOTICE in $installed"; exit 1; }
          done
          touch $out
        '';
        guide = pkgs.runCommand "ai-mirror-guide-check" { } ''
          doc=${ai-mirror}/share/doc/ai-mirror
          test "$(readlink -f ${ai-mirror}/bin/ai-mirror-AGENTS.md)" = "$doc/AGENTS.md"
          HOME=$TMPDIR ${ai-mirror}/bin/ai-mirror --help | grep -qF "$doc/AGENTS.md"
          # tests/test_guide.py checks the links; they may point to these two files only.
          cmp ${./AGENTS.md} $doc/AGENTS.md
          cmp ${./docs/usage.md} $doc/docs/usage.md
          touch $out
        '';
        cursor = pkgs.runCommand "ai-mirror-cursor-check" { } ''
          t=${cursor}/share/icons/ai-mirror-agent
          for c in default pointer text left_ptr hand2 xterm; do test -e $t/cursors/$c; done
          grep -qx 'Name=ai-mirror-agent' $t/index.theme
          ! grep -q Inherits $t/index.theme
          touch $out
        '';
        mcp-stdio = pkgs.buildNpmPackage {
          pname = "ai-mirror-mcp-stdio-test";
          version = "1";
          src = ./tests/mcp-sdk;
          npmDepsHash = "sha256-bDFMNxgJlsXgqrx/kuWyjeemIRh5mfmsLcMBCjmYJXo=";
          nativeBuildInputs = [ python ];
          dontNpmBuild = true;
          doCheck = true;
          checkPhase = ''
            node stdio.mjs ${./.}/tests/mcp_stdio_server.py
          '';
          installPhase = "touch $out";
        };
        # The microphone is its own opt-in on top of audio, and off by default (#141).
        microphone-option =
          let
            eval = settings: (lib.evalModules {
              modules = [
                self.homeManagerModules.default
                {
                  # Home Manager is not a flake input: stub the options the module writes.
                  options.assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; default = [ ]; };
                  options.home = lib.mkOption {
                    type = lib.types.submodule {
                      freeformType = lib.types.lazyAttrsOf lib.types.anything;
                      options.packages = lib.mkOption { type = lib.types.listOf lib.types.package; default = [ ]; };
                    };
                    default = { };
                  };
                  config = {
                    _module.freeformType = lib.types.lazyAttrsOf lib.types.anything;
                    _module.args.pkgs = pkgs;
                    programs.ai-mirror = { enable = true; integration = "hyprland"; } // settings;
                  };
                }
              ];
            }).config;
            wrapper = settings: lib.findFirst (p: (p.pname or "") == "ai-mirror") null (eval settings).home.packages;
            failing = settings: map (a: a.message) (lib.filter (a: !a.assertion) (eval settings).assertions);
            alone = failing { audio.microphone.enable = true; };
          in
          assert lib.any (lib.hasInfix "audio.enable") alone;
          assert failing { } == [ ] && failing { audio.enable = true; audio.microphone.enable = true; } == [ ];
          pkgs.runCommand "ai-mirror-microphone-option" { } ''
            # Positive checks only: `! grep` is exempt from errexit and could never fail.
            grep -q "unset AI_MIRROR_MICROPHONE" ${wrapper { }}/bin/ai-mirror
            grep -q "AI_MIRROR_MICROPHONE='1'" ${wrapper { audio.enable = true; audio.microphone.enable = true; }}/bin/ai-mirror
            grep -q "unset AI_MIRROR_MICROPHONE" ${wrapper { audio.enable = true; }}/bin/ai-mirror
            touch $out
          '';
        # The test-desktop setting is written only when enabled, and the packaged
        # program finds its modules: past the settings it stops at the missing keyring.
        seed =
          let
            files = settings: (lib.evalModules {
              modules = [
                self.homeManagerModules.default
                {
                  options.home = lib.mkOption { type = lib.types.lazyAttrsOf lib.types.anything; default = { }; };
                  options.xdg = lib.mkOption {
                    type = lib.types.submodule { options.configFile = lib.mkOption { type = lib.types.attrsOf lib.types.anything; default = { }; }; };
                    default = { };
                  };
                  config = {
                    _module.freeformType = lib.types.lazyAttrsOf lib.types.anything;
                    _module.args.pkgs = pkgs;
                    programs.ai-mirror = { enable = true; integration = "hyprland"; testDesktop = settings; };
                  };
                }
              ];
            }).config.xdg.configFile;
            name = "ai-mirror/test-desktop.json";
            on = files { enable = true; chromeProfile = "Profile 2"; extraLogins = [ "aws" ]; };
          in
          assert !(files { } ? ${name});
          pkgs.runCommand "ai-mirror-seed-check" { setting = on.${name}.text; } ''
            export HOME=$PWD/home
            unset DBUS_SESSION_BUS_ADDRESS
            mkdir -p home/.config/ai-mirror && mkdir -m 700 out
            code=0; ${ai-mirror}/libexec/ai-mirror-seed --out out 2> off || code=$?
            [ "$code" = 1 ]; grep -q testDesktop.enable off
            printf %s "$setting" > home/.config/ai-mirror/test-desktop.json
            code=0; ${ai-mirror}/libexec/ai-mirror-seed --out out 2> on || code=$?
            cat on
            [ "$code" = 1 ]; grep -q "keyring service does not answer" on
            [ -z "$(ls -A out)" ]
            touch $out
          '';
        # Speech is off unless enabled; a custom voice is copied with its sidecar (#142).
        speech-option =
          let
            wrapper = settings: lib.findFirst (p: (p.pname or "") == "ai-mirror") null ((lib.evalModules {
              modules = [
                self.homeManagerModules.default
                {
                  # Home Manager is not a flake input: stub the options the module writes.
                  options.assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; default = [ ]; };
                  options.home = lib.mkOption {
                    type = lib.types.submodule {
                      freeformType = lib.types.lazyAttrsOf lib.types.anything;
                      options.packages = lib.mkOption { type = lib.types.listOf lib.types.package; default = [ ]; };
                    };
                    default = { };
                  };
                  config = {
                    _module.freeformType = lib.types.lazyAttrsOf lib.types.anything;
                    _module.args.pkgs = pkgs;
                    programs.ai-mirror = { enable = true; integration = "hyprland"; } // settings;
                  };
                }
              ];
            }).config.home.packages);
            off = wrapper { };
            default = wrapper { speech.enable = true; };
            custom = wrapper { speech.enable = true; speech.voice = ./tests/fixtures/voice.onnx; };
          in
          pkgs.runCommand "ai-mirror-speech-option" { } ''
            for v in AI_MIRROR_SPEECH AI_MIRROR_PIPER AI_MIRROR_PIPER_VOICE; do
              grep -q "unset $v\b" ${off}/bin/ai-mirror
            done
            grep -q "AI_MIRROR_SPEECH='1'" ${default}/bin/ai-mirror
            default_voice=$(grep -o "AI_MIRROR_PIPER_VOICE='[^']*'" ${default}/bin/ai-mirror | cut -d"'" -f2)
            grep -q '"sample_rate": 22050' "$default_voice.json"
            voice=$(grep -o "AI_MIRROR_PIPER_VOICE='[^']*'" ${custom}/bin/ai-mirror | cut -d"'" -f2)
            case "$voice" in /nix/store/*-piper-voice/voice.onnx) ;; *) echo "custom voice not copied: $voice"; exit 1 ;; esac
            cmp "$voice" ${./tests/fixtures/voice.onnx}
            cmp "$voice.json" ${./tests/fixtures/voice.onnx.json}
            touch $out
          '';
        ocr-de =
          let
            germanMirror = (packagesFor pkgs [ "deu" ] false false null).ai-mirror;
            hyprctl = pkgs.writeShellScriptBin "hyprctl" ''
              case "$*" in
                'clients -j'|'monitors -j') printf '[]\n' ;;
                'activewindow -j') printf '{}\n' ;;
                'instances -j') printf '[{"instance":"fixture","wl_socket":"wayland-1"}]\n' ;;
                *) exit 1 ;;
              esac
            '';
            grim = pkgs.writeShellScriptBin "grim" ''
              cat "$AI_MIRROR_OCR_FIXTURE"
            '';
          in
          pkgs.runCommand "ai-mirror-ocr-de"
            {
              nativeBuildInputs = [
                pkgs.imagemagick
                pkgs.jq
                grim
                hyprctl
              ];
            }
            ''
              export XDG_RUNTIME_DIR="$TMPDIR"
              export TESSDATA_PREFIX="$TMPDIR/invalid"
              export AI_MIRROR_OCR_FIXTURE="$TMPDIR/fixture.ppm"
              magick -size 900x180 xc:white -font ${pkgs.dejavu_fonts}/share/fonts/truetype/DejaVuSans.ttf \
                -pointsize 60 -fill black -annotate +50+115 'Grüße aus Köln' "$AI_MIRROR_OCR_FIXTURE"
              # This fixture has no Wayland session, so doctor reports status 1.
              ${ai-mirror}/bin/ai-mirror doctor > default-doctor.json || test "$?" -eq 1
              ${germanMirror}/bin/ai-mirror doctor > german-doctor.json || test "$?" -eq 1
              jq -e '.ocr_languages == ["eng"]' default-doctor.json
              jq -e '.ocr_languages == ["deu", "eng"]' german-doctor.json
              # OCR checks the display belongs to the selected instance before grim (#146).
              HYPRLAND_INSTANCE_SIGNATURE=fixture WAYLAND_DISPLAY=wayland-1 \
                ${germanMirror}/bin/ai-mirror ocr --region '[100,200,450,90]' --language deu |
                jq -e '.lines | any(.text == "Grüße aus Köln" and .box[0] > 100 and .box[1] > 200
                                    and .box[0] + .box[2] < 550 and .box[1] + .box[3] < 290)'
              touch $out
            '';
        # Mirrors the checks Nixarchy runs when it installs a plugin.
        plugin = pkgs.runCommand "ai-mirror-plugin-check" { nativeBuildInputs = [ pkgs.jq ]; } ''
          m=${plugin}/manifest.json
          jq -e '.schemaVersion == 1 and (.id | test("^[A-Za-z0-9][A-Za-z0-9._-]*$")) and .name and .version
                 and (.kinds | index("bar-widget")) and .entryPoints.barWidget
                 and (.barWidget.defaultSection | IN("left", "center", "right"))' $m
          test -f ${plugin}/$(jq -r .entryPoints.barWidget $m)
          jq -e '(.kinds | index("overlay")) == null or (.entryPoints | has("overlay"))' $m
          test -f ${plugin}/$(jq -r '.entryPoints.overlay // .entryPoints.barWidget' $m)
          test -z "$(find ${plugin} -type l)"
          ! grep -rEw 'pacman|yay' ${plugin}
          grep -F '${ai-mirror}/libexec/ai-mirror-cursor' ${plugin}/AgentOverlay.qml
          test -x ${ai-mirror}/libexec/ai-mirror-cursor
          ! grep -r '@ai-mirror@' ${plugin}
          touch $out
        '';
      };

      devShells.${system}.default = pkgs.mkShell {
        packages = with pkgs; [ python pkg-config wayland-scanner wayland libxkbcommon wlr-protocols jq grim wl-clipboard tesseract wayland-utils glib.bin ];
        WLR_PROTO = "${pkgs.wlr-protocols}/share/wlr-protocols/unstable/wlr-virtual-pointer-unstable-v1.xml";
        GI_TYPELIB_PATH = lib.makeSearchPath "lib/girepository-1.0" [ pkgs.at-spi2-core pkgs.glib.out pkgs.gobject-introspection ];
      };
    };
}
