"""Domain routers: one module per part of the public API.

`app.py` mounts each of these with `include_router`, in the order its
handlers were declared when they all lived inline.
"""
