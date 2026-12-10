# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Reuse installed WhiteSur button artwork without changing GTK globally."""

from pathlib import Path

from gi.repository import GLib, Gtk


def find_assets():
    theme = Gtk.Settings.get_default().props.gtk_theme_name
    candidates = [
        Path(GLib.get_user_config_dir()) / 'gtk-4.0/windows-assets',
        Path(GLib.get_user_data_dir()) / 'themes' / theme
        / 'gtk-4.0/windows-assets',
        Path.home() / '.themes' / theme / 'gtk-4.0/windows-assets',
    ]
    candidates += [Path(root) / 'themes' / theme / 'gtk-4.0/windows-assets'
                   for root in GLib.get_system_data_dirs()]
    return next((path for path in candidates if all(
        (path / f'titlebutton-{kind}.png').is_file()
        for kind in ('close', 'minimize', 'maximize', 'restore'))), None)


def theme_css(assets, dark):
    if assets is None:
        return ''
    css = '''
    headerbar:backdrop > windowhandle {
      filter: none;
    }
    windowcontrols button,
    windowcontrols button:hover,
    windowcontrols button:active,
    windowcontrols button:backdrop {
      background-size: 16px 16px;
      opacity: 1;
    }
    windowcontrols button > image,
    windowcontrols button:hover > image,
    windowcontrols button:focus-visible > image {
      opacity: 0;
    }
    '''
    states = (
        ('', ''), (':backdrop', '-backdrop'),
        (':hover', '-hover'), (':focus-visible', '-hover'),
        (':backdrop:hover', '-backdrop-hover'),
        (':backdrop:focus-visible', '-backdrop-hover'),
        (':active', '-active'))
    for kind in ('close', 'minimize', 'maximize', 'restore'):
        selectors = ([f'windowcontrols button.{kind}'] if kind != 'restore'
                     else ['.maximized windowcontrols button.maximize',
                           '.fullscreen windowcontrols button.maximize'])
        for state, suffix in states:
            name = f'titlebutton-{kind}{suffix}'
            if dark and (assets / (name + '-dark.png')).is_file():
                name += '-dark'
            normal = assets / (name + '.png')
            retina = assets / (name + '@2.png')
            if not normal.is_file():
                continue
            image = f'url("{normal.as_uri()}")'
            if retina.is_file():
                image = f'-gtk-scaled({image}, url("{retina.as_uri()}"))'
            selector = ', '.join(s + state for s in selectors)
            css += f'{selector} {{ background-image: {image}; }}\n'
    return css
