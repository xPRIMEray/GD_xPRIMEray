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

# Reach budget presets (configured limits, not measured reach). "steps" 0 clears the operator override, so the
# authored/profile value applies. "scale" is the LIVE preview resolution scale owned by FilmController; 0.5 is
# its historical default, so Baseline reproduces the behaviour the scene had before this HUD existed.
const PRESET_BASELINE := {"label": "Baseline", "steps": 0,   "scale": 0.5,  "profile": 0}
const PRESET_EXTENDED := {"label": "Extended", "steps": 160, "scale": 0.5,  "profile": 0}
const PRESET_DETAIL   := {"label": "Detail",   "steps": 350, "scale": 1.0,  "profile": 0}
const PRESET_MOTION   := {"label": "Motion",   "steps": 0,   "scale": 0.25, "profile": 1}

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
@onready var _lock_label: Label              = $Margin/Vbox/LockLabel
@onready var _q_prev: Button                 = $Margin/Vbox/QRow/QPrevBtn
@onready var _q_label: Label                 = $Margin/Vbox/QRow/QLabel
@onready var _q_next: Button                 = $Margin/Vbox/QRow/QNextBtn
@onready var _recorder_btn: Button           = $Margin/Vbox/RecorderRow/RecorderBtn
@onready var _ledger_label: Label            = $Margin/Vbox/RecorderRow/LedgerLabel
@onready var _timer: Timer                   = $RefreshTimer

var _film: Node
var _rbr: Node
var _dial: Node
var _controller: Node
var _profile_setup_done := false
# Probe profile the scene authored, captured before this HUD can change anything. Baseline and Reset return to it.
var _authored_profile := 0


func _ready() -> void:
	_film = get_node_or_null(film_camera_path)
	_rbr  = get_node_or_null(ray_beam_renderer_path)
	_dial = get_node_or_null(field_dial_path)
	_controller = get_node_or_null(film_controller_path)
	if _film != null:
		_authored_profile = int(_film.get("ProbeProfileIndex"))
	_timer.wait_time = REFRESH_SECONDS
	_timer.timeout.connect(_refresh)
	visibility_changed.connect(_update_timer_state)
	_preset_baseline.pressed.connect(func(): _apply_preset(PRESET_BASELINE))
	_preset_extended.pressed.connect(func(): _apply_preset(PRESET_EXTENDED))
	_preset_detail.pressed.connect(func(): _apply_preset(PRESET_DETAIL))
	_preset_motion.pressed.connect(func(): _apply_preset(PRESET_MOTION))
	_reset_btn.pressed.connect(_on_reset)
	_q_prev.pressed.connect(_on_q_step.bind(true))
	_q_next.pressed.connect(_on_q_step.bind(false))
	_recorder_btn.pressed.connect(func(): toggle_recorder_configured())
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


# Budget controls change live-acquisition policy; never mutate it while a Formal acquisition is in flight.
func _budget_locked() -> bool:
	return _film != null and bool(_film.get("CathedralSnapshotLifecycleActive"))


func _on_profile_selected(index: int) -> void:
	if _film != null and not _budget_locked():
		_film.call("SetProbeProfileByIndex", index)
	_refresh()


# Same probe-view logic as the Q key (Shift+Q = previous), via the controller's GUI entry (Inspect disables key input): acquires when nothing is sealed, cycles views when sealed.
func _on_q_step(reverse: bool) -> void:
	if _controller != null and _controller.has_method("HandleProbeViewGuiInput"):
		_controller.call("HandleProbeViewGuiInput", reverse)
	_refresh()


# --- Formal transport recorder (GrinFilmCamera.RecordFormalTransportLedger) -----------------------------------------
# Two different facts are shown and must never be conflated:
#   configured  - the camera's current setting; it applies to the NEXT Formal acquisition only.
#   sealed      - whether the CURRENT sealed acquisition actually recorded a ledger (SealedFormalTransportLedgerAvailable).
# Toggling changes only the configured setting. It never touches a sealed acquisition and is refused while a Formal
# acquisition is in flight (the recorder is captured when that acquisition starts).
const LEDGER_NO_SEALED := "no_sealed_acquisition"
const LEDGER_RECORDED := "recorded"
const LEDGER_NOT_RECORDED := "not_recorded"
const LEDGER_UNKNOWN := "unknown"


# The key that toggles the recorder in the host scene (Workbench: L; Gallery: Shift+L, because plain L is Labels).
var recorder_key_hint := "L"


func recorder_configured() -> bool:
	return _film != null and bool(_film.get("RecordFormalTransportLedger"))


## Returns true when the configured setting changed. Refused (false) with no camera or while a Formal acquisition runs.
func toggle_recorder_configured() -> bool:
	if _film == null or _budget_locked():
		_refresh()
		return false
	_film.set("RecordFormalTransportLedger", not recorder_configured())
	_refresh()
	return true


## One of LEDGER_*. "unknown" only when the loaded build predates SealedFormalTransportLedgerAvailable.
func sealed_ledger_state() -> String:
	if _film == null or not bool(_film.get("ProbeViewAvailable")):
		return LEDGER_NO_SEALED
	var available: Variant = _film.get("SealedFormalTransportLedgerAvailable")
	if typeof(available) != TYPE_BOOL:
		return LEDGER_UNKNOWN
	return LEDGER_RECORDED if available else LEDGER_NOT_RECORDED


func _recorder_texts() -> Dictionary:
	var configured := recorder_configured()
	var sealed_text := "Sealed acquisition ledger: "
	match sealed_ledger_state():
		LEDGER_NO_SEALED:
			sealed_text += "no sealed acquisition"
		LEDGER_RECORDED:
			sealed_text += "recorded"
		LEDGER_NOT_RECORDED:
			sealed_text += "NOT recorded (recorder was off)"
		_:
			sealed_text += "unknown (build lacks the status)"
	return {
		"button": "Recorder (%s): %s" % [recorder_key_hint, "ON" if configured else "OFF"],
		"tooltip": "Configured recorder for the NEXT Formal acquisition (%s). Does not change a sealed acquisition; locked while one is acquiring." % recorder_key_hint,
		"ledger": sealed_text,
	}


func _on_probe_profile_changed(_stable_id, _display_name, _index) -> void:
	_sync_profile_option()


func _apply_preset(preset: Dictionary) -> void:
	if _film == null or _budget_locked():
		return
	# Clear the override first so a profile change cannot re-apply a stale one, then select the profile
	# (its live policy resets StepsPerRay), then apply this preset's budget.
	_set_steps_override(0)
	var profile: int = _authored_profile if preset == PRESET_BASELINE else int(preset["profile"])
	_film.call("SetProbeProfileByIndex", profile)
	_film.call("ApplySelectedProbeProfileForLive")
	if preset["steps"] > 0:
		_set_steps_override(int(preset["steps"]))
	_set_live_scale(float(preset["scale"]))
	_refresh()


# The override lives in GrinFilmCamera so it survives the live-policy re-application G performs on LIVE entry.
func _set_steps_override(steps: int) -> void:
	if _film != null and _film.has_method("SetOperatorStepsPerRayOverride"):
		_film.call("SetOperatorStepsPerRayOverride", steps)
	elif _rbr != null and steps > 0:
		_rbr.set("StepsPerRay", steps)


# The scale lives in FilmController, which reapplies it whenever LIVE preview quality is applied.
func _set_live_scale(value: float) -> void:
	if _controller != null and _controller.has_method("SetLivePreviewScale"):
		_controller.call("SetLivePreviewScale", value)
	elif _film != null:
		_film.set("FilmResolutionScale", value)


func _live_scale() -> float:
	if _controller != null and _controller.has_method("GetLivePreviewScale"):
		return float(_controller.call("GetLivePreviewScale"))
	return float(_film.get("FilmResolutionScale")) if _film != null else 0.0


func _on_steps_changed(value: float) -> void:
	if not _budget_locked():
		_set_steps_override(int(value))


func _on_reset() -> void:
	# Full return to the authored baseline: authored profile, its live policy, no step override, default scale.
	# _apply_preset is inert while a Formal acquisition is active, so sealed-snapshot authority is respected.
	_apply_preset(PRESET_BASELINE)


func _refresh() -> void:
	_sync_profile_option()
	# Step budget SpinBox — sync from RBR without triggering value_changed.
	if _rbr != null:
		_steps_spin.set_value_no_signal(int(_rbr.get("StepsPerRay")))
	var locked := _budget_locked()
	_lock_label.visible = locked
	_steps_spin.editable = _rbr != null and not locked
	_profile_option.disabled = _film == null or locked
	for b in [_preset_baseline, _preset_extended, _preset_detail, _preset_motion, _reset_btn]:
		b.disabled = _film == null or locked
	var sealed := _film != null and bool(_film.get("ProbeViewAvailable"))
	var recorder_texts := _recorder_texts()
	_recorder_btn.text = recorder_texts["button"]
	_recorder_btn.tooltip_text = recorder_texts["tooltip"]
	_recorder_btn.disabled = _film == null or locked
	_ledger_label.text = recorder_texts["ledger"]
	_q_prev.disabled = _controller == null or not sealed
	_q_next.disabled = _controller == null or locked
	if _film == null:
		_q_label.text = "Q: unavailable"
	elif locked:
		_q_label.text = "Q: Formal acquiring"
	elif sealed:
		_q_label.text = "Q: %s" % str(_film.get("CurrentProbeViewDisplayName"))
	else:
		_q_label.text = "Q: no sealed view"
	# Frame time and segs/pixel — from new GrinFilmCamera properties.
	var frame_ms_text := "— ms"
	var segs_px_text  := "— seg/px"
	if _film != null:
		var ms := float(_film.get("LastFrameRenderMs"))
		if ms > 0.0:
			frame_ms_text = "%.1f ms" % ms
		if not bool(_film.get("EnableFramePerf")):
			segs_px_text = "seg/px: counters off"
		else:
			var sp := float(_film.get("LastSegsPerPixel"))
			if sp > 0.0:
				segs_px_text = "%.1f seg/px" % sp
	var configured_text := "—"
	if _film != null:
		var steps_now := int(_rbr.get("StepsPerRay")) if _rbr != null else 0
		configured_text = "%d steps/ray · live scale %.2f" % [steps_now, _live_scale()]
	_metrics_label.text = "Configured: %s\nMeasured: step %s · %s" % [configured_text, frame_ms_text, segs_px_text]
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
