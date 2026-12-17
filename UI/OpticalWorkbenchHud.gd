extends PanelContainer

# Shared diagnostic HUD for Observatory Workbench and Hanging Portal.
# Instantiated by both scenes via OpticalWorkbenchHud.tscn.
#
# Controls: P-profile selector, preset reach budgets, manual step SpinBox,
# GRIN field readout, film coverage bar, frame-time and segs/pixel labels,
# reset-to-baseline button.
#
# Preset order matters: SetProbeProfileByIndex internally calls
# ApplySelectedProbeProfileLivePolicy which calls RestoreTestRunDefaults,
# resetting StepsPerRay to the scene-authored baseline. Step and scale
# overrides are applied AFTER the profile call so they take effect.

const REFRESH_SECONDS := 0.25

# Reach budget presets. Steps and scale are applied after profile selection.
# A steps value of 0 means "no step override; use profile default."
const PRESET_BASELINE := {"label": "Baseline", "steps": 80,  "scale": 0.25, "profile": 0}
const PRESET_EXTENDED := {"label": "Extended", "steps": 160, "scale": 0.5,  "profile": 0}
const PRESET_DETAIL   := {"label": "Detail",   "steps": 350, "scale": 1.0,  "profile": 0}
const PRESET_MOTION   := {"label": "Motion",   "steps": 0,   "scale": 0.0,  "profile": 1}

@export var film_camera_path: NodePath
@export var ray_beam_renderer_path: NodePath
@export var field_dial_path: NodePath
@export var film_controller_path: NodePath

@onready var _profile_option: OptionButton   = $Margin/Vbox/ProfileRow/ProfileOption
@onready var _preset_baseline: Button        = $Margin/Vbox/PresetRow/BaselineBtn
@onready var _preset_extended: Button        = $Margin/Vbox/PresetRow/ExtendedBtn
@onready var _preset_detail: Button          = $Margin/Vbox/PresetRow/DetailBtn
@onready var _preset_motion: Button          = $Margin/Vbox/PresetRow/MotionBtn
@onready var _steps_spin: SpinBox            = $Margin/Vbox/StepsRow/StepsSpin
@onready var _metrics_label: Label           = $Margin/Vbox/MetricsLabel
@onready var _coverage_bar: ProgressBar      = $Margin/Vbox/CoverageBar
@onready var _grin_label: Label              = $Margin/Vbox/GrinLabel
@onready var _reset_btn: Button              = $Margin/Vbox/ResetBtn
@onready var _timer: Timer                   = $RefreshTimer

var _film: Node
var _rbr: Node
var _dial: Node
var _controller: Node
var _profile_setup_done := false


func _ready() -> void:
	_film = get_node_or_null(film_camera_path)
	_rbr  = get_node_or_null(ray_beam_renderer_path)
	_dial = get_node_or_null(field_dial_path)
	_controller = get_node_or_null(film_controller_path)
	_timer.wait_time = REFRESH_SECONDS
	_timer.timeout.connect(_refresh)
	visibility_changed.connect(_update_timer_state)
	_preset_baseline.pressed.connect(func(): _apply_preset(PRESET_BASELINE))
	_preset_extended.pressed.connect(func(): _apply_preset(PRESET_EXTENDED))
	_preset_detail.pressed.connect(func(): _apply_preset(PRESET_DETAIL))
	_preset_motion.pressed.connect(func(): _apply_preset(PRESET_MOTION))
	_reset_btn.pressed.connect(_on_reset)
	_steps_spin.value_changed.connect(_on_steps_changed)
	_profile_option.item_selected.connect(_on_profile_selected)
	if _film != null and _film.has_signal("ProbeProfileChanged"):
		_film.connect("ProbeProfileChanged", Callable(self, "_on_probe_profile_changed"))
	_setup_profile_option()
	_update_timer_state()
	_refresh()


func _update_timer_state() -> void:
	if not is_node_ready():
		return
	if is_visible_in_tree():
		if _timer.is_stopped():
			_timer.start()
	else:
		_timer.stop()


func _setup_profile_option() -> void:
	_profile_option.clear()
	if _film == null:
		_profile_option.disabled = true
		_profile_setup_done = false
		return
	var count := int(_film.get("ProbeProfileCount"))
	for i in count:
		_profile_option.add_item(str(_film.call("GetProbeProfileDisplayNameByIndex", i)), i)
	_profile_option.disabled = false
	_profile_setup_done = true
	_sync_profile_option()


func _sync_profile_option() -> void:
	if not _profile_setup_done or _film == null:
		return
	_profile_option.select(int(_film.get("ProbeProfileIndex")))


func _on_profile_selected(index: int) -> void:
	if _film != null:
		_film.call("SetProbeProfileByIndex", index)


func _on_probe_profile_changed(_stable_id, _display_name, _index) -> void:
	_sync_profile_option()


func _apply_preset(preset: Dictionary) -> void:
	if _film == null:
		return
	# Select profile first (resets StepsPerRay to scene baseline via RestoreTestRunDefaults).
	_film.call("SetProbeProfileByIndex", preset["profile"])
	# Apply step and scale overrides AFTER profile call so they take effect.
	if preset["steps"] > 0 and _rbr != null:
		_rbr.set("StepsPerRay", preset["steps"])
	if preset["scale"] > 0.0:
		_film.set("FilmResolutionScale", preset["scale"])
	_refresh()


func _on_steps_changed(value: float) -> void:
	if _rbr != null:
		_rbr.set("StepsPerRay", int(value))


func _on_reset() -> void:
	# Restores profile defaults including StepsPerRay; then resets FilmResolutionScale
	# to the Baseline preset value because ApplySelectedProbeProfileForLive does not
	# touch the scale.
	if _film != null and _film.has_method("ApplySelectedProbeProfileForLive"):
		_film.call("ApplySelectedProbeProfileForLive")
		_film.set("FilmResolutionScale", PRESET_BASELINE["scale"])
	_refresh()


func _refresh() -> void:
	_sync_profile_option()
	# Step budget SpinBox — sync from RBR without triggering value_changed.
	if _rbr != null:
		_steps_spin.set_value_no_signal(int(_rbr.get("StepsPerRay")))
	_steps_spin.editable = _rbr != null
	# Frame time and segs/pixel — from new GrinFilmCamera properties.
	var frame_ms_text := "— ms"
	var segs_px_text  := "— seg/px"
	if _film != null:
		var ms := float(_film.get("LastFrameRenderMs"))
		if ms > 0.0:
			frame_ms_text = "%.1f ms" % ms
		var sp := float(_film.get("LastSegsPerPixel"))
		if sp > 0.0:
			segs_px_text = "%.1f seg/px" % sp
	_metrics_label.text = "Frame: %s  ·  %s" % [frame_ms_text, segs_px_text]
	# Film coverage bar (snapshot-active only).
	var pct := 0.0
	if _film != null and bool(_film.get("CathedralSnapshotLifecycleActive")):
		var processed := int(_film.get("CathedralSnapshotProcessedPixelCount"))
		var total     := int(_film.get("CathedralSnapshotTotalPixelCount"))
		if total > 0:
			pct = float(processed) / float(total) * 100.0
	_coverage_bar.value = pct
	# GRIN field readout.
	var grin_text := "G  —"
	if _dial != null and _dial.has_method("GetFieldStrength"):
		var amp := float(_dial.call("GetFieldStrength"))
		grin_text = "G  %.3f" % amp
		if _dial.has_method("GetFieldStateName"):
			grin_text += "  ·  %s" % str(_dial.call("GetFieldStateName"))
	_grin_label.text = grin_text
