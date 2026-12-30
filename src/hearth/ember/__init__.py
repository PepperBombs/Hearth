"""Ember: a conversational agent that reads memories only as the owner granted them.

It is an ordinary agent of the core. Nothing here opens the core's database or
uses the owner channel.
"""

PURPOSE = "ember chat"  # the only purpose Ember declares
MODEL_NAME = "qwen3.5-4b-q4_k_m"
PROVIDER = f"provider:{MODEL_NAME}"  # the party behind the agent; needs disclose grants
