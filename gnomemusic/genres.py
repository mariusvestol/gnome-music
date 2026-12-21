# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Shared normalization for library and terminal browsing."""

import re
import unicodedata


def normalized(text):
    return unicodedata.normalize('NFKC', ' '.join(text.split())).casefold()


def genre_labels(values):
    # Semicolons support multiple labels stored in a single Genre field.
    # Slashes and commas can belong to names (e.g. R&B/Soul), so keep them.
    result = {}
    for value in values:
        for part in re.split(r'[;\x1f]', value or ''):
            name = ' '.join(part.split())
            if name:
                key = normalized(name)
                if key in ('fransk', 'french', 'français'):
                    key, name = 'fransk', 'French'
                result.setdefault(key, name)
    return result


def song_genres(song):
    return genre_labels(song.props.genres or ())
