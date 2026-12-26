"""A player that finds music by name and plays it, as a music service's does. Home Assistant's
demo players either search or play, never both."""

from homeassistant.components.media_player import (
    BrowseMedia,
    MediaClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    SearchMedia,
)


async def async_setup_platform(hass, config, async_add_entities, discovery_info=None):
    async_add_entities([MusicPlayer()])


class MusicPlayer(MediaPlayerEntity):
    _attr_name = "Parlour speaker"
    _attr_unique_id = "parlour_speaker"
    _attr_should_poll = False
    _attr_state = MediaPlayerState.IDLE
    _attr_volume_level = 0.5
    _attr_supported_features = (
        MediaPlayerEntityFeature.SEARCH_MEDIA
        | MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.NEXT_TRACK
        | MediaPlayerEntityFeature.VOLUME_SET
    )

    async def async_search_media(self, query):
        found = BrowseMedia(
            title="Clair de Lune",
            media_class=MediaClass.TRACK,
            media_content_id="track-1",
            media_content_type=MediaType.MUSIC,
            can_play=True,
            can_expand=False,
        )
        return SearchMedia(result=[found])

    async def async_play_media(self, media_type, media_id, **kwargs):
        self._attr_media_title = "Clair de Lune"
        self._set(MediaPlayerState.PLAYING)

    async def async_media_play(self):
        self._set(MediaPlayerState.PLAYING)

    async def async_media_pause(self):
        self._set(MediaPlayerState.PAUSED)

    async def async_media_next_track(self):
        self._attr_media_title = "Another"
        self.async_write_ha_state()

    async def async_set_volume_level(self, volume):
        self._attr_volume_level = volume
        self.async_write_ha_state()

    def _set(self, state):
        self._attr_state = state
        self.async_write_ha_state()
