"""TMview live data bridge.

Serves TMview trade mark search results as JSON. Every call fetches live from
TMview, and every outbound request leaves through a configured proxy pool.
"""

__version__ = "1.0.0"
