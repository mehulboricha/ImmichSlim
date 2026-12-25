import React, { useEffect, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { api } from '../api/client';
import type { ConversionProfile } from '../types';

interface ProfileOptionsEditorProps {
  profile: ConversionProfile;
  globalAgeDays?: number;
  onGlobalAgeChange?: (days: number) => void;
  onChange: (next: ConversionProfile) => void;
  onRequireLiveConfirm: (cb: () => void) => void;
  defaultAdvancedOpen?: boolean;
}

export const ProfileOptionsEditor: React.FC<ProfileOptionsEditorProps> = ({
  profile,
  globalAgeDays = 365,
  onGlobalAgeChange,
  onChange,
  onRequireLiveConfirm,
  defaultAdvancedOpen = false,
}) => {
  const [advancedOpen, setAdvancedOpen] = useState(defaultAdvancedOpen);
  const [previewVideoName, setPreviewVideoName] = useState('IMG_1234_h265.mp4');
  const [previewPhotoName, setPreviewPhotoName] = useState('IMG_1234.heic');

  const effectiveConversionAge = profile.conversion_age_days ?? globalAgeDays;

  useEffect(() => {
    api
      .previewFilename('IMG_1234.mov', 'video', profile)
      .then((r) => setPreviewVideoName(r.output_filename))
      .catch(() => {});
    api
      .previewFilename('IMG_1234.jpg', 'photo', profile)
      .then((r) => setPreviewPhotoName(r.output_filename))
      .catch(() => {});
  }, [profile]);

  const handleLivePolicyChange = (policy: 'keep' | 'strip' | 'compress_mov') => {
    if (policy === 'strip' && !profile.live_photo.strip_confirmed) {
      onRequireLiveConfirm(() => {
        onChange({
          ...profile,
          live_photo: { ...profile.live_photo, policy: 'strip', strip_confirmed: true },
        });
      });
    } else {
      onChange({ ...profile, live_photo: { ...profile.live_photo, policy } });
    }
  };

  return (
    <div className="space-y-4">
      {/* Live Filename Preview */}
      <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800 flex flex-wrap gap-6 text-xs">
        <div>
          <span className="text-slate-400">Photo Preview:</span>{' '}
          <code className="text-slate-300">IMG_1234.jpg</code> -&gt;{' '}
          <code className="text-emerald-300 font-semibold">{previewPhotoName}</code>
        </div>
        <div>
          <span className="text-slate-400">Video Preview:</span>{' '}
          <code className="text-slate-300">IMG_1234.mov</code> -&gt;{' '}
          <code className="text-indigo-300 font-semibold">{previewVideoName}</code>
        </div>
      </div>

      {/* Conversion Age & Live Photo Rules */}
      <div
        className={`grid grid-cols-1 md:grid-cols-2 ${
          profile.live_photo.policy !== 'keep' ? 'lg:grid-cols-4' : 'lg:grid-cols-2'
        } gap-4 pt-2 border-t border-slate-800`}
      >
        <div>
          <label className="text-xs text-slate-400 block mb-1">
            Conversion Age Rule (Photos &amp; Videos)
          </label>
          {profile.builtin && onGlobalAgeChange ? (
            <div className="space-y-1.5">
              <div className="flex flex-wrap gap-1">
                {[
                  { d: 180, label: '6m' },
                  { d: 365, label: '1y (Default)' },
                  { d: 730, label: '2y' },
                ].map((opt) => (
                  <button
                    key={opt.d}
                    type="button"
                    onClick={() => onGlobalAgeChange(opt.d)}
                    className={`px-2 py-1 rounded-lg border text-[11px] transition ${
                      globalAgeDays === opt.d
                        ? 'bg-indigo-500/20 border-indigo-500/40 text-indigo-300'
                        : 'bg-slate-900 border-slate-700 text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  min={0}
                  value={globalAgeDays}
                  onChange={(e) => onGlobalAgeChange(Math.max(0, Number(e.target.value)))}
                  className="input-field text-xs"
                />
                <span className="text-[11px] text-slate-500 shrink-0">days</span>
              </div>
            </div>
          ) : (
            <div className="space-y-1.5">
              <div className="flex flex-wrap gap-1">
                <button
                  type="button"
                  onClick={() => onChange({ ...profile, conversion_age_days: null })}
                  className={`px-2 py-1 rounded-lg border text-[11px] transition ${
                    profile.conversion_age_days === null || profile.conversion_age_days === undefined
                      ? 'bg-indigo-500/20 border-indigo-500/40 text-indigo-300'
                      : 'bg-slate-900 border-slate-700 text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Global ({globalAgeDays}d)
                </button>
                {[
                  { d: 180, label: '6m' },
                  { d: 365, label: '1y' },
                  { d: 730, label: '2y' },
                ].map((opt) => (
                  <button
                    key={opt.d}
                    type="button"
                    onClick={() => onChange({ ...profile, conversion_age_days: opt.d })}
                    className={`px-2 py-1 rounded-lg border text-[11px] transition ${
                      profile.conversion_age_days === opt.d
                        ? 'bg-indigo-500/20 border-indigo-500/40 text-indigo-300'
                        : 'bg-slate-900 border-slate-700 text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  min={0}
                  value={effectiveConversionAge}
                  onChange={(e) =>
                    onChange({
                      ...profile,
                      conversion_age_days: Math.max(0, Number(e.target.value)),
                    })
                  }
                  className="input-field text-xs"
                  placeholder="365"
                />
                <span className="text-[11px] text-slate-500 shrink-0">days</span>
              </div>
            </div>
          )}
          <p className="text-[10px] text-slate-500 mt-1">
            Only convert media &ge; {effectiveConversionAge} days old
          </p>
        </div>

        <div>
          <label className="text-xs text-slate-400 block mb-1">iOS Live Photo Policy</label>
          <select
            value={profile.live_photo.policy}
            onChange={(e) => handleLivePolicyChange(e.target.value as any)}
            className="input-field text-xs"
          >
            <option value="keep">Keep / Skip Live Photos (Default)</option>
            <option value="strip">Convert to Still Photo (Strip .MOV)</option>
            <option value="compress_mov">Compress Live Photo .MOV</option>
          </select>
        </div>
        {profile.live_photo.policy !== 'keep' && (
          <>
            <div>
              <label className="text-xs text-slate-400 block mb-1">Live Photo Age Rule</label>
              <select
                value={profile.live_photo.age_mode}
                onChange={(e) =>
                  onChange({
                    ...profile,
                    live_photo: { ...profile.live_photo, age_mode: e.target.value as any },
                  })
                }
                className="input-field text-xs"
              >
                <option value="same_as_global">Same as Conversion Age ({effectiveConversionAge}d)</option>
                <option value="immediate">Strip Immediately (0 Days)</option>
                <option value="custom_days">Custom Days</option>
              </select>
              {profile.live_photo.age_mode === 'custom_days' && (
                <input
                  type="number"
                  min={0}
                  value={profile.live_photo.custom_age_days}
                  onChange={(e) =>
                    onChange({
                      ...profile,
                      live_photo: { ...profile.live_photo, custom_age_days: Number(e.target.value) },
                    })
                  }
                  className="input-field text-xs mt-2"
                  placeholder="Custom days (e.g. 30)"
                />
              )}
            </div>
            <div>
              <label className="text-xs text-slate-400 block mb-1">
                External Live .MOV Max Duration:{' '}
                <strong>{profile.live_photo.external_max_duration_sec.toFixed(1)}s</strong>
              </label>
              <input
                type="range"
                min={2}
                max={15}
                step={0.5}
                value={profile.live_photo.external_max_duration_sec}
                onChange={(e) =>
                  onChange({
                    ...profile,
                    live_photo: {
                      ...profile.live_photo,
                      external_max_duration_sec: Number(e.target.value),
                    },
                  })
                }
                className="w-full accent-amber-500 mt-2"
              />
              <p className="text-[10px] text-slate-500">
                Double-safety ffprobe limit (2.0s – 15.0s, default 5.0s)
              </p>
              <label className="flex items-center gap-2 text-xs text-slate-300 mt-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={profile.live_photo.include_android_motion_photos}
                  onChange={(e) =>
                    onChange({
                      ...profile,
                      live_photo: {
                        ...profile.live_photo,
                        include_android_motion_photos: e.target.checked,
                      },
                    })
                  }
                />
                Also strip Android Motion Photos (.MP.jpg)
              </label>
            </div>
          </>
        )}
      </div>

      {/* Expandable Advanced Options Drawer */}
      <div className="pt-2 border-t border-slate-800">
        <button
          type="button"
          onClick={() => setAdvancedOpen(!advancedOpen)}
          className="flex items-center gap-2 text-xs font-semibold text-indigo-300 hover:text-indigo-200"
        >
          {advancedOpen ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          Advanced Photo &amp; Video Conversion Options
        </button>

        {advancedOpen && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 mt-4 pt-4 border-t border-slate-800/70">
            {/* Photo Options */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300">
                  Photo Conversion
                </h4>
                <label className="text-xs flex items-center gap-1.5 text-slate-300">
                  <input
                    type="checkbox"
                    checked={profile.photo.enabled}
                    onChange={(e) =>
                      onChange({ ...profile, photo: { ...profile.photo, enabled: e.target.checked } })
                    }
                  />
                  Enabled
                </label>
              </div>
              <div className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <label className="text-slate-400 block mb-1">Target Format</label>
                  <select
                    value={profile.photo.target_format}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        photo: { ...profile.photo, target_format: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="heic">HEIC (Default)</option>
                    <option value="avif">AVIF</option>
                    <option value="webp">WebP</option>
                    <option value="jpg">JPEG (Optimized)</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Quality ({profile.photo.quality})</label>
                  <input
                    type="range"
                    min={1}
                    max={100}
                    value={profile.photo.quality}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        photo: { ...profile.photo, quality: Number(e.target.value) },
                      })
                    }
                    className="w-full accent-indigo-500 mt-2"
                  />
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Max Resolution</label>
                  <select
                    value={profile.photo.max_resolution}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        photo: { ...profile.photo, max_resolution: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="original">Original (No Resize)</option>
                    <option value="4k">4K (3840px)</option>
                    <option value="12mp">12MP (4032px)</option>
                    <option value="2560">2560px</option>
                    <option value="1080p">1080p (1920px)</option>
                    <option value="custom">Custom px</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">RAW Policy</label>
                  <select
                    value={profile.photo.raw_policy}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        photo: { ...profile.photo, raw_policy: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="skip">Skip RAW (Default)</option>
                    <option value="convert">Convert RAW to Target</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Color Profile</label>
                  <select
                    value={profile.photo.color_profile}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        photo: { ...profile.photo, color_profile: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="preserve">Preserve Original / Display P3</option>
                    <option value="srgb">Convert to sRGB</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Filename Suffix</label>
                  <input
                    type="text"
                    value={profile.photo.filename_suffix}
                    placeholder="None (extension change only)"
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        photo: { ...profile.photo, filename_suffix: e.target.value },
                      })
                    }
                    className="input-field text-xs"
                  />
                </div>
                <div className="col-span-2 pt-1">
                  <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={Boolean(profile.photo.skip_hdr_gain_map_photos)}
                      onChange={(e) =>
                        onChange({
                          ...profile,
                          photo: { ...profile.photo, skip_hdr_gain_map_photos: e.target.checked },
                        })
                      }
                    />
                    Skip Ultra HDR / Apple Gain-Map photos (preserves HDR gain map)
                  </label>
                </div>
              </div>
            </div>

            {/* Video Options */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300">
                  Video Conversion
                </h4>
                <label className="text-xs flex items-center gap-1.5 text-slate-300">
                  <input
                    type="checkbox"
                    checked={profile.video.enabled}
                    onChange={(e) =>
                      onChange({ ...profile, video: { ...profile.video, enabled: e.target.checked } })
                    }
                  />
                  Enabled
                </label>
              </div>
              <div className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <label className="text-slate-400 block mb-1">Target Codec</label>
                  <select
                    value={profile.video.target_codec}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        video: { ...profile.video, target_codec: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="h265">H.265 / HEVC (Default)</option>
                    <option value="av1">AV1</option>
                    <option value="h264">H.264 / AVC</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Encoder Engine</label>
                  <select
                    value={profile.video.encoder_engine}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        video: { ...profile.video, encoder_engine: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="videotoolbox">Apple VideoToolbox HW (Default)</option>
                    <option value="software">Software CPU (libx265 / libsvtav1 / libx264)</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">
                    {profile.video.encoder_engine === 'videotoolbox'
                      ? `VideoToolbox -q:v (${profile.video.vt_quality})`
                      : `Software CRF (${profile.video.crf})`}
                  </label>
                  <input
                    type="range"
                    min={profile.video.encoder_engine === 'videotoolbox' ? 1 : 0}
                    max={profile.video.encoder_engine === 'videotoolbox' ? 100 : 51}
                    value={
                      profile.video.encoder_engine === 'videotoolbox'
                        ? profile.video.vt_quality
                        : profile.video.crf
                    }
                    onChange={(e) => {
                      const val = Number(e.target.value);
                      onChange({
                        ...profile,
                        video:
                          profile.video.encoder_engine === 'videotoolbox'
                            ? { ...profile.video, vt_quality: val }
                            : { ...profile.video, crf: val },
                      });
                    }}
                    className="w-full accent-indigo-500 mt-2"
                  />
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Max Resolution</label>
                  <select
                    value={profile.video.max_resolution}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        video: { ...profile.video, max_resolution: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="1080p">1080p (Default)</option>
                    <option value="original">Original (No Scale)</option>
                    <option value="4k">4K (2160p)</option>
                    <option value="1440p">1440p</option>
                    <option value="720p">720p</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">HDR / Dolby Vision</label>
                  <select
                    value={profile.video.hdr_mode}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        video: { ...profile.video, hdr_mode: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="preserve_10bit">Preserve 10-bit HDR (HLG/PQ)</option>
                    <option value="tonemap_sdr">Tone-Map HDR to SDR (Rec.709)</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Audio Handling</label>
                  <select
                    value={profile.video.audio_mode}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        video: { ...profile.video, audio_mode: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="copy">Copy Original Audio (Default)</option>
                    <option value="aac_192">AAC 192k</option>
                    <option value="aac_128">AAC 128k</option>
                    <option value="opus_128">Opus 128k</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Suffix Mode</label>
                  <select
                    value={profile.video.suffix_mode}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        video: { ...profile.video, suffix_mode: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="codec_dynamic">Dynamic (_h265 / _av1 / _h264)</option>
                    <option value="custom">Custom Suffix</option>
                    <option value="none">None</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Container</label>
                  <select
                    value={profile.video.target_container}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        video: { ...profile.video, target_container: e.target.value as any },
                      })
                    }
                    className="input-field text-xs"
                  >
                    <option value="mp4">MP4 (.mp4)</option>
                    <option value="mkv">MKV (.mkv)</option>
                    <option value="mov">MOV (.mov)</option>
                  </select>
                </div>
                <div className="col-span-2">
                  <label className="text-slate-400 block mb-1">
                    Always-Skip Video Suffixes (comma-separated, e.g. _h265)
                  </label>
                  <input
                    type="text"
                    value={(profile.video.skip_optimized_suffixes || []).join(', ')}
                    onChange={(e) =>
                      onChange({
                        ...profile,
                        video: {
                          ...profile.video,
                          skip_optimized_suffixes: e.target.value
                            .split(',')
                            .map((x) => x.trim())
                            .filter(Boolean),
                        },
                      })
                    }
                    className="input-field text-xs"
                  />
                </div>
                <div className="col-span-2 pt-1 flex flex-wrap gap-4">
                  <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={profile.video.skip_if_already_target_codec}
                      onChange={(e) =>
                        onChange({
                          ...profile,
                          video: { ...profile.video, skip_if_already_target_codec: e.target.checked },
                        })
                      }
                    />
                    Smart Pre-Skip if already target codec &amp; &lt;= target resolution
                  </label>
                  <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={profile.video.skip_high_fps_slowmo ?? true}
                      onChange={(e) =>
                        onChange({
                          ...profile,
                          video: { ...profile.video, skip_high_fps_slowmo: e.target.checked },
                        })
                      }
                    />
                    Skip high-FPS Slow-Mo (&gt;= {profile.video.slowmo_fps_threshold ?? 65}fps)
                  </label>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
