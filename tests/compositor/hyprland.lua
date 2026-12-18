hl.config({
  animations = { enabled = false },
  debug = { disable_logs = false },
  misc = { disable_hyprland_logo = true, disable_splash_rendering = true },
  xwayland = { enabled = false },
})

hl.monitor({ output = "Virtual-1", disabled = true })
hl.monitor({ output = "", mode = "800x600@60", position = "0x0", scale = 1 })
hl.monitor({ output = "FIXTURE2", mode = "800x600@60", position = "800x0", scale = 1 })
hl.workspace_rule({ workspace = "9", monitor = "FIXTURE2", default = true })

hl.bind("SUPER + SHIFT + ESCAPE", hl.dsp.exec_cmd("ai-mirror control off"), { locked = true })
