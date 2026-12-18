// The Steam build ships without the intro movie, so CanvasForMagician.movie is null.
// PlayVideo then throws before the first tutorial level is started, and Update throws
// whenever Esc is pressed. The patcher sends that class's MovieTexture calls here,
// where a missing movie counts as one that has already finished.
using UnityEngine;

namespace CatchMeRevival
{
    public static class MovieGuard
    {
        public static void Play(MovieTexture m) { if (m != null) m.Play(); }
        public static void Stop(MovieTexture m) { if (m != null) m.Stop(); }
        public static bool get_isPlaying(MovieTexture m) { return m != null && m.isPlaying; }
        public static AudioClip get_audioClip(MovieTexture m) { return m != null ? m.audioClip : null; }
        // Not 0: EndVideo must run after StealingLevelController.Start has finished.
        public static float get_duration(MovieTexture m) { return m != null ? m.duration : 0.1f; }
    }
}
