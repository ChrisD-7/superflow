"""Turning speech into text.

catalogue.py  which models SuperFlow offers, and what their files must look like
store.py      downloading, checking and deleting models
service.py    the part the app talks to
worker.py     a separate, locked program that runs the model
lock.py       the lock around that program
engines.py    the speech engines, which only run inside the worker
fit.py        how well each model suits this computer
"""
