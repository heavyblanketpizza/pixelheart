"""The AI designer: a provider-neutral LLM layer that edits a character through validated tools.

The designer uses Pillow for sheet preparation and never imports Qt.
Only model discovery and providers touch the network.
"""
