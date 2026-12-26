"""Explicit Electron comparison only. Requires the intact legacy desktop."""
import test_core_startup


class Startup(test_core_startup.Startup):
    second_host = 'electron'
