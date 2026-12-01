#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cron entrypoint; all update decisions and locking live in the plugin class."""
import os
import sys
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)
from btjschallenge_main import btjschallenge_main

if __name__ == '__main__':
    result = btjschallenge_main().SyncGeoDatabase({'scheduled': '1'})
    print(result.get('msg', ''))
    sys.exit(0 if result.get('status') else 1)
