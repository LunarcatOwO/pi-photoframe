#!/usr/bin/env python3
# Makes an invisible mouse cursor theme, so no pointer shows on the frame.
# cage and Chromium (photoframe-kiosk.service) load it through XCURSOR_PATH.
#   blank-cursor.py /opt/photoframe/cursors
import os, struct, sys

NAMES = """default left_ptr arrow top_left_arrow pointer hand hand1 hand2 pointing_hand
text xterm ibeam wait watch progress left_ptr_watch half-busy crosshair cross move fleur
all-scroll grab grabbing openhand closedhand not-allowed crossed_circle no-drop help
question_arrow context-menu cell copy alias vertical-text col-resize row-resize
n-resize s-resize e-resize w-resize ne-resize nw-resize se-resize sw-resize ew-resize
ns-resize nesw-resize nwse-resize sb_h_double_arrow sb_v_double_arrow h_double_arrow
v_double_arrow size_hor size_ver size_bdiag size_fdiag top_side bottom_side left_side
right_side top_left_corner top_right_corner bottom_left_corner bottom_right_corner
zoom-in zoom-out dnd-none""".split()

def xcursor(sizes=(24, 32, 48, 64)):
    # Xcursor file: header, table of contents, then one 1x1 fully transparent image per size
    img_type, hdr = 0xfffd0002, 16
    toc_len = 12 * len(sizes)
    chunk_len = 36 + 4
    out = struct.pack("<4sIII", b"Xcur", hdr, 0x10000, len(sizes))
    for i, s in enumerate(sizes):
        out += struct.pack("<III", img_type, s, hdr + toc_len + i * chunk_len)
    for s in sizes:
        out += struct.pack("<IIIIIIIIII", 36, img_type, s, 1, 1, 1, 0, 0, 0, 0)
    return out

root = sys.argv[1]
theme = os.path.join(root, "default")
cdir = os.path.join(theme, "cursors")
os.makedirs(cdir, exist_ok=True)
with open(os.path.join(theme, "index.theme"), "w") as f:
    f.write("[Icon Theme]\nName=PhotoFrame blank\nComment=Invisible cursor\n")
data = xcursor()
for n in NAMES:
    with open(os.path.join(cdir, n), "wb") as f:
        f.write(data)
