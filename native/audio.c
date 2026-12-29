// SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
// All calls run on the GLib main context. GStreamer owns the audio threads.
#include <gio/gio.h>
#include <gst/gst.h>
#include <math.h>

typedef struct {
    double master;
    double fade;
} Gain;

static Gain *gain_for(GstElement *deck)
{
    Gain *gain = g_object_get_data(G_OBJECT(deck), "music-deck-gain");
    if (!gain) {
        gain = g_new(Gain, 1);
        *gain = (Gain){1, 1};
        g_object_set_data_full(G_OBJECT(deck), "music-deck-gain", gain, g_free);
    }
    return gain;
}

void music_audio_volume(GstElement *deck, double master, int muted)
{
    Gain *gain = gain_for(deck);
    gain->master = CLAMP(master, 0., 1.);
    g_object_set(deck, "volume", gain->master * gain->fade,
                 "mute", (gboolean)muted, NULL);
}

void music_audio_fade(GstElement *deck, double fraction)
{
    Gain *gain = gain_for(deck);
    gain->fade = CLAMP(fraction, 0., 1.);
    g_object_set(deck, "volume", gain->master * gain->fade, NULL);
}

void music_audio_eq(GSettings *settings, GstElement *eq, GstElement *preamp,
                    GstElement *limiter)
{
    gboolean enabled = g_settings_get_boolean(settings, "equalizer-enabled");
    gboolean limit = enabled || g_settings_get_boolean(settings, "replaygain");
    double db = enabled ? g_settings_get_double(settings, "equalizer-preamp") : 0.;
    GVariant *values = g_settings_get_value(settings, "equalizer-bands");
    gsize count;
    const double *bands = g_variant_get_fixed_array(values, &count, sizeof(double));
    if (limit)
        g_object_set(limiter, "enabled", TRUE, NULL);
    // Apply headroom before raising bands, and restore unity last on bypass.
    if (enabled)
        g_object_set(preamp, "volume", pow(10., db / 20.), NULL);
    char key[] = "band0";
    for (gsize i = 0; i < 10; i++) {
        key[4] = (char)('0' + i);
        double value = enabled && i < count && isfinite(bands[i]) ? bands[i] : 0.;
        g_object_set(eq, key, CLAMP(value, -24., 12.), NULL);
    }
    if (!enabled)
        g_object_set(preamp, "volume", 1., NULL);
    if (!limit)
        g_object_set(limiter, "enabled", FALSE, NULL);
    g_variant_unref(values);
}

double music_audio_position(GstElement *deck)
{
    gint64 position;
    if (!gst_element_query_position(deck, GST_FORMAT_TIME, &position) || position < 0)
        return -1.;
    return (double)position / GST_SECOND;
}

int music_audio_seek(GstElement *deck, double seconds, double rate, int accurate)
{
    if (!isfinite(seconds) || seconds < 0 || seconds >= (double)G_MAXINT64 / GST_SECOND
            || !isfinite(rate) || rate <= 0)
        return FALSE;
    GstSeekFlags flags = GST_SEEK_FLAG_FLUSH |
        (accurate ? GST_SEEK_FLAG_ACCURATE : GST_SEEK_FLAG_KEY_UNIT);
    return gst_element_seek(deck, rate, GST_FORMAT_TIME, flags,
                            GST_SEEK_TYPE_SET, (gint64)(seconds * GST_SECOND),
                            GST_SEEK_TYPE_NONE, -1);
}

// A single main-context source sleeps until the preload/fade boundary. Only
// overlapping audio needs a regular gain update. Release everything on cancel.
typedef struct {
    GSource source;
    GWeakRef owner;
    GstElement *active;
    GstElement *outgoing;
    double duration;
    double seconds;
    gint64 start;
    gint64 interval;
} Transition;

enum { PRELOAD, CROSSFADE, FINISHED };

static gboolean dispatch(GSource *source, GSourceFunc unused, gpointer data)
{
    (void)unused;
    (void)data;
    Transition *t = (Transition *)source;
    GObject *owner = g_weak_ref_get(&t->owner);
    if (!owner)
        return G_SOURCE_REMOVE;
    gint64 now = g_source_get_time(source);
    int event = FINISHED;
    double remaining = 0.;
    if (t->interval) {
        double elapsed = (now - t->start) / (double)G_USEC_PER_SEC;
        double fraction = CLAMP(elapsed / t->seconds, 0., 1.);
        // Equal power for unrelated tracks: cos²(angle) + sin²(angle) = 1.
        double angle = G_PI_2 * fraction;
        if (t->outgoing)
            music_audio_fade(t->outgoing, fraction == 1. ? 0. : cos(angle));
        music_audio_fade(t->active, sin(angle));
        if (fraction < 1.) {
            g_source_set_ready_time(source, now + t->interval);
            g_object_unref(owner);
            return G_SOURCE_CONTINUE;
        }
    } else {
        double position = music_audio_position(t->active);
        remaining = t->duration - position;
        double lead = t->seconds > 0. ? MIN(t->seconds, t->duration / 2.) : 2.;
        if (position < 0 || remaining > lead) {
            double delay = position < 0 ? .25 : CLAMP(remaining - lead, .01, 5.);
            g_source_set_ready_time(source, now + (gint64)(delay * G_USEC_PER_SEC));
            g_object_unref(owner);
            return G_SOURCE_CONTINUE;
        }
        event = t->seconds > 0 ? CROSSFADE : PRELOAD;
    }
    if (!g_source_is_destroyed(source))
        g_signal_emit_by_name(owner, "transition-due", event, remaining);
    g_object_unref(owner);
    return G_SOURCE_REMOVE;
}

static void finalize(GSource *source)
{
    Transition *t = (Transition *)source;
    g_weak_ref_clear(&t->owner);
    gst_clear_object(&t->active);
    gst_clear_object(&t->outgoing);
}

guint music_audio_watch(GObject *owner, GstElement *active, GstElement *outgoing,
                        double duration, double seconds)
{
    static GSourceFuncs funcs = { .dispatch = dispatch, .finalize = finalize };
    double fade = gain_for(active)->fade;
    gboolean fading = outgoing || fade < 1.;
    if (!fading && (!(duration > 0) || !isfinite(duration)))
        return 0;
    GSource *source = g_source_new(&funcs, sizeof(Transition));
    Transition *t = (Transition *)source;
    g_weak_ref_init(&t->owner, owner);
    t->active = gst_object_ref(active);
    t->duration = duration;
    t->seconds = seconds;
    if (fading) {
        if (outgoing)
            t->outgoing = gst_object_ref(outgoing);
        // If the old stream ended early, finish the incoming envelope
        // on its own in at most 200 ms, starting at its current gain.
        t->seconds = outgoing ? MAX(.04, seconds) : .2;
        // Short fades need smaller steps. Long ones keep the 40 ms cadence.
        t->interval = CLAMP(t->seconds * 10000., 8000., 40000.);
        // Recover time from the sine envelope, independent of volume/mute.
        double progress = asin(fade) / G_PI_2;
        t->start = g_get_monotonic_time() -
            (gint64)(progress * t->seconds * G_USEC_PER_SEC);
    }
    g_source_set_name(source, "Music playback transition");
    g_source_set_ready_time(source, 0);
    guint id = g_source_attach(source, NULL);
    g_source_unref(source);
    return id;
}
