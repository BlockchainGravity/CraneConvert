"""Keyboard map mirroring the author's DaVinci Resolve keyboard preset.

Each entry notes the Resolve command it mirrors. Note the non-default choices:
Selection = O (Resolve default A, so Mark Out is unbound) and Snapping = P (default N).
Shifted punctuation is listed both ways ("Shift+," and "<") so it matches on any layout.
"""

KEYS: dict[str, list[str]] = {
    "select_tool": ["O"],                         # editPointer   (Selection Mode; Resolve default is A)
    "blade_tool": ["B"],                          # editBlade
    "snapping": ["P"],                            # editSnapping  (Resolve default is N)
    "split": ["Ctrl+B", "Ctrl+\\"],               # editBladeRazor, editM2SplitClip
    "delete": ["Backspace"],                      # editBackspace (delete, leave gap)
    "ripple_delete": ["Del", "Shift+Backspace"],  # editDelete    (ripple delete)
    "undo": ["Ctrl+Z", "`"],                      # editUndo
    "redo": ["Ctrl+Shift+Z"],                     # editRedo
    "play": ["Space"],                            # controlPlayToggle
    "reverse": ["J"],                             # controlPlayReverse
    "stop": ["K"],                                # controlStop
    "step_back": ["Left"],                        # controlStepReverse
    "step_fwd": ["Right"],                        # controlStepForward
    "prev_edit": ["Up"],                          # controlClipPrev
    "next_edit": ["Down"],                        # controlClipNext
    "start": ["Home"],                            # controlTimelineStart
    "end": ["End"],                               # controlTimelineEnd
    "first_frame": [";"],                         # controlFirstFrame
    "last_frame": ["'"],                          # controlLastFrame
    "nudge_back": [","],                          # editNudgeTrimStepNudgeReverse
    "nudge_fwd": ["."],                           # editNudgeTrimStepNudgeForward
    "nudge_back5": ["Shift+,", "<"],              # editNudgeTrimStepTrimMultiFrameLeft
    "nudge_fwd5": ["Shift+.", ">"],               # editNudgeTrimStepTrimMultiFrameRight
    "mark_in": ["I"],                             # markIn  (markOut is unbound in the preset: O is Selection)
    "mark_clip": ["X"],                           # markClip
    "enable": ["D"],                              # editClipEnabled
    "fade_in_playhead": ["Shift+Alt+D"],          # trimFadeInToPlayhead
    "fade_out_playhead": ["Shift+Alt+G"],         # trimFadeOutToPlayhead
    "match_frame": ["F"],                         # editMatchFrame
    "select_at_playhead": ["Shift+V"],            # editSelectItemAtPlayhead
    "select_all": ["Ctrl+A"],                     # editSelectAll
    "deselect": ["Ctrl+Shift+A"],                 # editDeselectAll
    "copy": ["Ctrl+C"],                           # editCopy
    "cut": ["Ctrl+X"],                            # editCut
    "ripple_cut": ["Ctrl+Shift+X"],               # editRippleCut
    "paste": ["Ctrl+V"],                          # editPaste (also: paste links)
    "paste_insert": ["Ctrl+Shift+V"],             # editPasteInsert
    "insert": ["F9"],                             # editInsertOverwriteActionInsert
    "overwrite": ["F10"],                         # editInsertOverwriteActionOverwrite
    "place_on_top": ["F12"],                      # editInsertOverwriteActionPlaceOnTop
    "append": ["Shift+F12"],                      # editInsertOverwriteActionAppendAtEnd
    "zoom_in": ["Ctrl+=", "Ctrl++"],              # viewZoomSubZoomIn
    "zoom_out": ["Ctrl+-"],                       # viewZoomSubZoomOut
    "zoom_fit": ["Shift+Z"],                      # viewZoomSubZoomToFit
    "loop": ["Ctrl+/"],                           # controlLoop
    "play_in_out": ["Alt+/"],                     # controlPlayAroundToPlayInToOut
    "import": ["Ctrl+I"],                         # fileImportMedia
    "focus_pool": ["Ctrl+2"],                     # viewActiveWindowSelectionMediaPoolClips
    "focus_source": ["Ctrl+3"],                   # viewActiveWindowSelectionSourceViewer
    "focus_timeline": ["Ctrl+4"],                 # viewActiveWindowSelectionTimeline
    "focus_timeline_viewer": ["Ctrl+5"],          # viewActiveWindowSelectionTimelineViewer
}

HELP = [
    ("O", "Selection tool"), ("B", "Blade tool"), ("P", "Snapping on/off"),
    ("Ctrl+B · Ctrl+\\", "Split clips at the playhead"), ("Backspace", "Delete (leave gap)"),
    ("Del · Shift+Backspace", "Ripple delete"), ("Ctrl+Z · `", "Undo"), ("Ctrl+Shift+Z", "Redo"),
    ("Space / J / K", "Play-pause / reverse / stop"), ("← / →", "Step one frame"),
    ("↑ / ↓", "Previous / next edit"), ("Home / End", "Timeline start / end"), ("; / '", "First / last frame of clip"),
    (", / .", "Nudge clip 1 frame"), ("Shift+, / Shift+.", "Nudge clip 5 frames"),
    ("I · X", "Mark In · Mark Clip (Out is a button — O is Selection in your setup)"),
    ("D", "Enable / disable clip"), ("F", "Match frame"), ("Shift+V", "Select clip at playhead"),
    ("Drag a clip's top corner", "Fade in / out (video and audio lanes separately)"),
    ("Shift+Alt+D / Shift+Alt+G", "Fade in / out to the playhead (video + audio)"),
    ("Ctrl+C / X / V", "Copy / cut / paste (Ctrl+V with links on the clipboard adds them)"),
    ("Ctrl+Shift+X", "Ripple cut"), ("F9 / F10 / F12 / Shift+F12", "Insert / overwrite / place on top / append"),
    ("Ctrl+= / Ctrl+- / Shift+Z", "Zoom timeline in / out / fit"), ("Ctrl+/", "Loop"), ("Alt+/", "Play In to Out"),
    ("Ctrl+I", "Import video / audio files (or drag them in from Explorer)"),
    ("Ctrl+2 / 3 / 4 / 5", "Media Pool / Source / Timeline / Timeline viewer"),
]
