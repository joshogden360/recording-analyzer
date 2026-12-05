"""Screen-recording analysis for UI/UX debugging.

A multimodal model watches the whole recording, picture and narration together, in clips;
a second pass merges what it logged into distinct issues; a third pass re-watches each issue
to confirm it and pick the frame that shows it. See README.md.
"""

__version__ = "0.1.0"
