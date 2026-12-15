import React, { useEffect, useState } from 'react';
import {
  Activity,
  Bell,
  CalendarClock,
  ChevronDown,
  ChevronUp,
  Cpu,
  FolderKanban,
  HardDrive,
  Lock,
  Plus,
  Save,
  Sliders,
  Trash2,
  Users,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  ConversionProfile,
  ExternalSourceConfig,
  ImmichUserConfig,
  RootConfig,
  TempStats,
} from '../types';

type SubTab =
  | 'profiles'
  | 'performance'
  | 'load_guard'
  | 'users'
  | 'external'
  | 'notifications'
  | 'auth';

interface SettingsTabProps {
  config: RootConfig;
  profiles: ConversionProfile[];
  tempStats: TempStats;
  initialSubTab?: SubTab;
  onSaveConfig: (cfg: RootConfig) => Promise<void>;
  onProfilesChanged: () => Promise<void>;
  onCleanTemp: () => Promise<void>;
  onRequireLiveConfirm: (cb: () => void) => void;
  onAuthChanged?: (status: { username: string; is_default_password: boolean }) => void;
  onSubTabChange?: (subTab: SubTab) => void;
}

export const SettingsTab: React.FC<SettingsTabProps> = ({
  config,
  profiles,
  tempStats,
  initialSubTab = 'profiles',
  onSaveConfig,
  onProfilesChanged,
  onCleanTemp,
  onRequireLiveConfirm,
  onAuthChanged,
  onSubTabChange,
}) => {
  const [subTab, setSubTab] = useState<SubTab>(initialSubTab);
  const [currPass, setCurrPass] = useState('');
  const [newUsername, setNewUsername] = useState(config.auth?.username || 'ImmichSlim');
  const [newPass, setNewPass] = useState('');
  const [confirmPass, setConfirmPass] = useState('');
  const [authMsg, setAuthMsg] = useState('');

  useEffect(() => {
    setSubTab(initialSubTab);
  }, [initialSubTab]);
  const [draft, setDraft] = useState<RootConfig>(structuredClone(config));
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState('');
  const [advancedOpen, setAdvancedOpen] = useState(false);

  // Active editing profile state
  const activeProf =
    profiles.find((p) => p.id === draft.app.active_profile_id) || profiles[0];
  const [profDraft, setProfDraft] = useState<ConversionProfile>(structuredClone(activeProf));
  const [customName, setCustomName] = useState('');
  const [previewVideoName, setPreviewVideoName] = useState('IMG_1234_h265.mp4');
  const [previewPhotoName, setPreviewPhotoName] = useState('IMG_1234.heic');

  // Test feedback states
  const [testResult, setTestResult] = useState<string>('');
  const [scheduleOut, setScheduleOut] = useState<{ launchd_plist: string; cron_line: string; install_hint: string } | null>(null);
  const [schedHour, setSchedHour] = useState(2);
  const [schedMin, setSchedMin] = useState(30);

  useEffect(() => {
    setDraft(structuredClone(config));
  }, [config]);

  useEffect(() => {
    const found = profiles.find((p) => p.id === draft.app.active_profile_id) || profiles[0];
    if (found) setProfDraft(structuredClone(found));
  }, [draft.app.active_profile_id, profiles]);

  useEffect(() => {
    if (!profDraft) return;
    api.previewFilename('IMG_1234.mov', 'video', profDraft).then((r) => setPreviewVideoName(r.output_filename)).catch(() => {});
    api.previewFilename('IMG_1234.jpg', 'photo', profDraft).then((r) => setPreviewPhotoName(r.output_filename)).catch(() => {});
  }, [profDraft]);

  const handleSaveAll = async () => {
    setSaving(true);
    setStatusMsg('');
    try {
      // If editing a custom profile, persist it too
      if (!profDraft.builtin) {
        await api.saveProfile(profDraft);
      }
      await onSaveConfig(draft);
      await onProfilesChanged();
      setStatusMsg('Settings saved to ./data/config.yaml');
    } catch (err: any) {
      setStatusMsg(`Save failed: ${err.message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSaveAsCustomProfile = async () => {
    const name = (customName || `${profDraft.name} Custom`).trim();
    const id = `custom_${name.toLowerCase().replace(/[^a-z0-9]+/g, '_')}_${Date.now().toString().slice(-4)}`;
    const newProf: ConversionProfile = {
      ...structuredClone(profDraft),
      id,
      name,
      builtin: false,
      description: 'User-defined conversion profile',
    };
    await api.saveProfile(newProf);
    const updated = { ...draft, app: { ...draft.app, active_profile_id: id } };
    await onSaveConfig(updated);
    await onProfilesChanged();
    setCustomName('');
    setStatusMsg(`Saved custom profile "${name}"`);
  };

  const handleDeleteCustomProfile = async (id: string) => {
    await api.deleteProfile(id);
    await onProfilesChanged();
    setDraft((d) => ({ ...d, app: { ...d.app, active_profile_id: 'immichslim_default' } }));
  };

  const handleLivePolicyChange = (policy: 'keep' | 'strip' | 'compress_mov') => {
    if (policy === 'strip' && !profDraft.live_photo.strip_confirmed) {
      onRequireLiveConfirm(() => {
        setProfDraft((p) => ({
          ...p,
          live_photo: { ...p.live_photo, policy: 'strip', strip_confirmed: true },
        }));
      });
    } else {
      setProfDraft((p) => ({ ...p, live_photo: { ...p.live_photo, policy } }));
    }
  };

  const subTabs: { id: SubTab; label: string; icon: React.FC<any> }[] = [
    { id: 'profiles', label: 'Profiles & Conversion', icon: Sliders },
    { id: 'performance', label: 'Workers & .temp/', icon: Cpu },
    { id: 'load_guard', label: 'Server Load Guard', icon: Activity },
    { id: 'users', label: 'Immich Users', icon: Users },
    { id: 'external', label: 'Samba / External', icon: HardDrive },
    { id: 'notifications', label: 'Webhooks & Schedule', icon: Bell },
    { id: 'auth', label: 'Account & Security', icon: Lock },
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white">Settings</h1>
          <p className="text-xs text-slate-400">
            Stored locally in <code className="text-indigo-300">./data/config.yaml</code> · Secrets masked in UI
          </p>
        </div>
        <div className="flex items-center gap-3">
          {statusMsg && <span className="text-xs text-emerald-400">{statusMsg}</span>}
          <button onClick={handleSaveAll} disabled={saving} className="btn-primary">
            <Save className="w-3.5 h-3.5" /> {saving ? 'Saving...' : 'Save Configuration'}
          </button>
        </div>
      </div>

      {/* Sub-Tabs */}
      <div className="flex flex-wrap gap-1.5 border-b border-slate-800 pb-3">
        {subTabs.map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              onClick={() => {
                setSubTab(t.id);
                onSubTabChange?.(t.id);
              }}
              className={`px-3 py-2 rounded-xl text-xs font-medium inline-flex items-center gap-2 transition ${
                subTab === t.id
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {t.label}
            </button>
          );
        })}
      </div>

      {testResult && (
        <div className="p-3 rounded-xl bg-slate-900 border border-indigo-500/40 text-xs text-indigo-200">
          {testResult}
        </div>
      )}

      {/* 1. PROFILES & CONVERSION OPTIONS */}
      {subTab === 'profiles' && profDraft && (
        <div className="space-y-4">
          <div className="glass-card p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Active Conversion Profile</label>
                <div className="flex items-center gap-2 flex-wrap">
                  <select
                    value={draft.app.active_profile_id}
                    onChange={(e) =>
                      setDraft({ ...draft, app: { ...draft.app, active_profile_id: e.target.value } })
                    }
                    className="input-field w-auto text-xs"
                  >
                    {profiles.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} {p.builtin ? '(Built-in)' : '(Custom)'}
                      </option>
                    ))}
                  </select>
                  {!profDraft.builtin && (
                    <button
                      onClick={() => handleDeleteCustomProfile(profDraft.id)}
                      className="btn-secondary text-rose-300 border-rose-500/30"
                    >
                      <Trash2 className="w-3.5 h-3.5" /> Delete Custom
                    </button>
                  )}
                </div>
                <p className="text-[11px] text-slate-400">{profDraft.description}</p>
              </div>

              <div className="flex items-center gap-2">
                <input
                  type="text"
                  placeholder="New custom profile name..."
                  value={customName}
                  onChange={(e) => setCustomName(e.target.value)}
                  className="input-field w-48 text-xs"
                />
                <button onClick={handleSaveAsCustomProfile} className="btn-secondary text-xs">
                  <Plus className="w-3.5 h-3.5" /> Save as Custom
                </button>
              </div>
            </div>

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

            {/* Live Photo Policy & Age Override */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-2 border-t border-slate-800">
              <div>
                <label className="text-xs text-slate-400 block mb-1">iOS Live Photo Policy</label>
                <select
                  value={profDraft.live_photo.policy}
                  onChange={(e) => handleLivePolicyChange(e.target.value as any)}
                  className="input-field text-xs"
                >
                  <option value="keep">Keep / Skip Live Photos (Default)</option>
                  <option value="strip">Convert to Still Photo (Strip .MOV)</option>
                  <option value="compress_mov">Compress Live Photo .MOV</option>
                </select>
              </div>
              <div>
                <label className="text-xs text-slate-400 block mb-1">Live Photo Age Rule</label>
                <select
                  value={profDraft.live_photo.age_mode}
                  onChange={(e) =>
                    setProfDraft({
                      ...profDraft,
                      live_photo: { ...profDraft.live_photo, age_mode: e.target.value as any },
                    })
                  }
                  className="input-field text-xs"
                >
                  <option value="same_as_global">Same as Global Age (Default)</option>
                  <option value="immediate">Strip Immediately (0 Days)</option>
                  <option value="custom_days">Custom Days</option>
                </select>
                {profDraft.live_photo.age_mode === 'custom_days' && (
                  <input
                    type="number"
                    min={0}
                    value={profDraft.live_photo.custom_age_days}
                    onChange={(e) =>
                      setProfDraft({
                        ...profDraft,
                        live_photo: { ...profDraft.live_photo, custom_age_days: Number(e.target.value) },
                      })
                    }
                    className="input-field text-xs mt-2"
                    placeholder="Custom days (e.g. 30)"
                  />
                )}
              </div>
              <div>
                <label className="text-xs text-slate-400 block mb-1">
                  External Live .MOV Max Duration: <strong>{profDraft.live_photo.external_max_duration_sec.toFixed(1)}s</strong>
                </label>
                <input
                  type="range"
                  min={2}
                  max={15}
                  step={0.5}
                  value={profDraft.live_photo.external_max_duration_sec}
                  onChange={(e) =>
                    setProfDraft({
                      ...profDraft,
                      live_photo: {
                        ...profDraft.live_photo,
                        external_max_duration_sec: Number(e.target.value),
                      },
                    })
                  }
                  className="w-full accent-amber-500 mt-2"
                />
                <p className="text-[10px] text-slate-500">Double-safety ffprobe limit (2.0s – 15.0s, default 5.0s)</p>
                <label className="flex items-center gap-2 text-xs text-slate-300 mt-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={profDraft.live_photo.include_android_motion_photos}
                    onChange={(e) =>
                      setProfDraft({
                        ...profDraft,
                        live_photo: {
                          ...profDraft.live_photo,
                          include_android_motion_photos: e.target.checked,
                        },
                      })
                    }
                  />
                  Also strip Android Motion Photos (.MP.jpg)
                </label>
              </div>
            </div>

            {/* Expandable Advanced Options Drawer */}
            <div className="pt-2 border-t border-slate-800">
              <button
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
                      <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300">Photo Conversion</h4>
                      <label className="text-xs flex items-center gap-1.5 text-slate-300">
                        <input
                          type="checkbox"
                          checked={profDraft.photo.enabled}
                          onChange={(e) =>
                            setProfDraft({ ...profDraft, photo: { ...profDraft.photo, enabled: e.target.checked } })
                          }
                        />
                        Enabled
                      </label>
                    </div>
                    <div className="grid grid-cols-2 gap-3 text-xs">
                      <div>
                        <label className="text-slate-400 block mb-1">Target Format</label>
                        <select
                          value={profDraft.photo.target_format}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              photo: { ...profDraft.photo, target_format: e.target.value as any },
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
                        <label className="text-slate-400 block mb-1">Quality ({profDraft.photo.quality})</label>
                        <input
                          type="range"
                          min={1}
                          max={100}
                          value={profDraft.photo.quality}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              photo: { ...profDraft.photo, quality: Number(e.target.value) },
                            })
                          }
                          className="w-full accent-indigo-500 mt-2"
                        />
                      </div>
                      <div>
                        <label className="text-slate-400 block mb-1">Max Resolution</label>
                        <select
                          value={profDraft.photo.max_resolution}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              photo: { ...profDraft.photo, max_resolution: e.target.value as any },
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
                          value={profDraft.photo.raw_policy}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              photo: { ...profDraft.photo, raw_policy: e.target.value as any },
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
                          value={profDraft.photo.color_profile}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              photo: { ...profDraft.photo, color_profile: e.target.value as any },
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
                          value={profDraft.photo.filename_suffix}
                          placeholder="None (extension change only)"
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              photo: { ...profDraft.photo, filename_suffix: e.target.value },
                            })
                          }
                          className="input-field text-xs"
                        />
                      </div>
                    </div>
                  </div>

                  {/* Video Options */}
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300">Video Conversion</h4>
                      <label className="text-xs flex items-center gap-1.5 text-slate-300">
                        <input
                          type="checkbox"
                          checked={profDraft.video.enabled}
                          onChange={(e) =>
                            setProfDraft({ ...profDraft, video: { ...profDraft.video, enabled: e.target.checked } })
                          }
                        />
                        Enabled
                      </label>
                    </div>
                    <div className="grid grid-cols-2 gap-3 text-xs">
                      <div>
                        <label className="text-slate-400 block mb-1">Target Codec</label>
                        <select
                          value={profDraft.video.target_codec}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: { ...profDraft.video, target_codec: e.target.value as any },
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
                          value={profDraft.video.encoder_engine}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: { ...profDraft.video, encoder_engine: e.target.value as any },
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
                          {profDraft.video.encoder_engine === 'videotoolbox'
                            ? `VideoToolbox -q:v (${profDraft.video.vt_quality})`
                            : `Software CRF (${profDraft.video.crf})`}
                        </label>
                        <input
                          type="range"
                          min={profDraft.video.encoder_engine === 'videotoolbox' ? 1 : 0}
                          max={profDraft.video.encoder_engine === 'videotoolbox' ? 100 : 51}
                          value={
                            profDraft.video.encoder_engine === 'videotoolbox'
                              ? profDraft.video.vt_quality
                              : profDraft.video.crf
                          }
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            setProfDraft({
                              ...profDraft,
                              video:
                                profDraft.video.encoder_engine === 'videotoolbox'
                                  ? { ...profDraft.video, vt_quality: val }
                                  : { ...profDraft.video, crf: val },
                            });
                          }}
                          className="w-full accent-indigo-500 mt-2"
                        />
                      </div>
                      <div>
                        <label className="text-slate-400 block mb-1">Max Resolution</label>
                        <select
                          value={profDraft.video.max_resolution}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: { ...profDraft.video, max_resolution: e.target.value as any },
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
                          value={profDraft.video.hdr_mode}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: { ...profDraft.video, hdr_mode: e.target.value as any },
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
                          value={profDraft.video.audio_mode}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: { ...profDraft.video, audio_mode: e.target.value as any },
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
                          value={profDraft.video.suffix_mode}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: { ...profDraft.video, suffix_mode: e.target.value as any },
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
                          value={profDraft.video.target_container}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: { ...profDraft.video, target_container: e.target.value as any },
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
                          value={(profDraft.video.skip_optimized_suffixes || []).join(', ')}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: {
                                ...profDraft.video,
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
                      <label className="col-span-2 flex items-center gap-2 text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={profDraft.video.skip_if_already_target_codec}
                          onChange={(e) =>
                            setProfDraft({
                              ...profDraft,
                              video: {
                                ...profDraft.video,
                                skip_if_already_target_codec: e.target.checked,
                              },
                            })
                          }
                        />
                        Smart Pre-Skip if already target codec &amp; &lt;= target resolution
                      </label>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 2. PERFORMANCE & .TEMP STORAGE */}
      {subTab === 'performance' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="glass-card p-5 space-y-4 text-xs">
            <h3 className="text-sm font-semibold text-white">Worker Concurrency &amp; Safety Guardrails</h3>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-slate-400 block mb-1">Parallel Photo Workers</label>
                <input
                  type="number"
                  min={1}
                  max={16}
                  value={draft.performance.photo_workers}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, photo_workers: Number(e.target.value) },
                    })
                  }
                  className="input-field"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Parallel Video Workers</label>
                <input
                  type="number"
                  min={1}
                  max={8}
                  value={draft.performance.video_workers}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, video_workers: Number(e.target.value) },
                    })
                  }
                  className="input-field"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Minimum Space Savings (%)</label>
                <input
                  type="number"
                  min={0}
                  max={90}
                  value={draft.performance.min_savings_percent}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, min_savings_percent: Number(e.target.value) },
                    })
                  }
                  className="input-field"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Global Age Default (Days)</label>
                <input
                  type="number"
                  min={0}
                  value={draft.performance.global_age_days}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, global_age_days: Number(e.target.value) },
                    })
                  }
                  className="input-field"
                />
              </div>
            </div>
            <div className="pt-3 border-t border-slate-800 space-y-2">
              <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={draft.performance.prevent_mac_sleep}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, prevent_mac_sleep: e.target.checked },
                    })
                  }
                />
                Prevent macOS Sleep during batches (<code>caffeinate</code>)
              </label>
              <div className="flex items-center gap-3">
                <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.performance.pause_on_low_battery}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        performance: { ...draft.performance, pause_on_low_battery: e.target.checked },
                      })
                    }
                  />
                  Pause if on MacBook battery below (%)
                </label>
                <input
                  type="number"
                  min={5}
                  max={95}
                  value={draft.performance.min_battery_percent}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, min_battery_percent: Number(e.target.value) },
                    })
                  }
                  className="input-field w-20"
                />
              </div>
            </div>
          </div>

          <div className="glass-card p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <FolderKanban className="w-4 h-4 text-cyan-400" /> Self-Contained .temp/ Scratch Storage
              </h3>
              <button onClick={onCleanTemp} className="btn-secondary text-xs">
                <Trash2 className="w-3.5 h-3.5 text-rose-400" /> Clean .temp Now
              </button>
            </div>
            <div className="p-4 rounded-xl bg-slate-900/80 border border-slate-800 space-y-1 text-xs">
              <div className="flex justify-between">
                <span className="text-slate-400">Scratch Path:</span>
                <code className="text-cyan-300">{tempStats.temp_dir}</code>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Current Usage:</span>
                <strong className="text-white">{tempStats.human_size}</strong>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Files / Dirs:</span>
                <span>
                  {tempStats.file_count} files / {tempStats.dir_count} dirs
                </span>
              </div>
            </div>
            <p className="text-[11px] text-slate-400">
              Automatic Lifecycle Cleanup sweeps <code>./.temp</code> on server/CLI startup, deletes each asset&apos;s scratch files immediately after completion/skip/error, and wipes <code>./.temp</code> on shutdown.
            </p>
          </div>
        </div>
      )}

      {/* 3. SERVER LOAD GUARD */}
      {subTab === 'load_guard' && (
        <div className="glass-card p-5 space-y-4 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">Smart Server Load Guard (Raspberry Pi / NAS Protection)</h3>
            <label className="flex items-center gap-2 text-slate-200">
              <input
                type="checkbox"
                checked={draft.load_guard.enabled}
                onChange={(e) =>
                  setDraft({ ...draft, load_guard: { ...draft.load_guard, enabled: e.target.checked } })
                }
              />
              Enable Load Guard
            </label>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <label className="text-slate-400 block mb-1">Polling Method</label>
              <select
                value={draft.load_guard.method}
                onChange={(e) =>
                  setDraft({ ...draft, load_guard: { ...draft.load_guard, method: e.target.value as any } })
                }
                className="input-field"
              >
                <option value="http">HTTP Endpoint (/load)</option>
                <option value="ssh">SSH (/proc/loadavg)</option>
              </select>
            </div>
            <div>
              <label className="text-slate-400 block mb-1">Max 1m Load Threshold</label>
              <input
                type="number"
                step="0.5"
                value={draft.load_guard.max_load_threshold}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    load_guard: { ...draft.load_guard, max_load_threshold: Number(e.target.value) },
                  })
                }
                className="input-field"
              />
            </div>
            <div>
              <label className="text-slate-400 block mb-1">Poll Interval (Seconds)</label>
              <input
                type="number"
                min={2}
                value={draft.load_guard.poll_interval_sec}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    load_guard: { ...draft.load_guard, poll_interval_sec: Number(e.target.value) },
                  })
                }
                className="input-field"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-4 pt-2 border-t border-slate-800/80">
            <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
              <input
                type="checkbox"
                checked={draft.load_guard.check_immich_jobs}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    load_guard: { ...draft.load_guard, check_immich_jobs: e.target.checked },
                  })
                }
              />
              Also monitor Immich Server Job Queue (<code>/api/jobs</code>)
            </label>
            {draft.load_guard.check_immich_jobs && (
              <div className="w-full space-y-3 pt-2">
                <div className="flex flex-wrap items-center gap-3">
                  <span className="text-slate-400">Max queued jobs:</span>
                  <input
                    type="number"
                    min={1}
                    value={draft.load_guard.max_immich_queued_jobs}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        load_guard: {
                          ...draft.load_guard,
                          max_immich_queued_jobs: Number(e.target.value),
                        },
                      })
                    }
                    className="input-field w-24"
                  />
                  {(() => {
                    const adminUser = draft.immich_users.find((u) => u.enabled && u.is_admin === true);
                    const extAdmin = draft.external_sources.find((s) => s.immich_admin_url && s.immich_admin_api_key);
                    const hasDedicated = Boolean(draft.load_guard.immich_admin_url && draft.load_guard.immich_admin_api_key);
                    const sourceLabel = hasDedicated
                      ? 'Using dedicated Load Guard Admin Key'
                      : adminUser
                      ? `Auto-detected Admin User: ${adminUser.name}`
                      : extAdmin
                      ? `Using External Source Admin Key: ${extAdmin.name}`
                      : 'No Admin key detected yet — test an Admin user in Immich Users or enter one below';
                    return (
                      <span
                        className={`px-2.5 py-1 rounded-lg text-[11px] ${
                          hasDedicated || adminUser || extAdmin
                            ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                            : 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
                        }`}
                      >
                        {sourceLabel}
                      </span>
                    );
                  })()}
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <input
                    type="text"
                    placeholder="Optional Dedicated Immich Admin URL (e.g. http://YOUR_IMMICH_SERVER:2283)"
                    value={draft.load_guard.immich_admin_url || ''}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        load_guard: { ...draft.load_guard, immich_admin_url: e.target.value },
                      })
                    }
                    className="input-field"
                  />
                  <input
                    type="password"
                    placeholder="Optional Dedicated Immich Admin API Key (for /api/jobs)"
                    value={draft.load_guard.immich_admin_api_key || ''}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        load_guard: { ...draft.load_guard, immich_admin_api_key: e.target.value },
                      })
                    }
                    className="input-field"
                  />
                </div>
              </div>
            )}
          </div>

          {draft.load_guard.method === 'http' ? (
            <div>
              <label className="text-slate-400 block mb-1">HTTP Endpoint URL</label>
              <input
                type="text"
                value={draft.load_guard.http_url}
                onChange={(e) =>
                  setDraft({ ...draft, load_guard: { ...draft.load_guard, http_url: e.target.value } })
                }
                placeholder="http://YOUR_SERVER_IP:9095/load"
                className="input-field"
              />
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
              <input
                type="text"
                placeholder="SSH Host / IP"
                value={draft.load_guard.ssh_host}
                onChange={(e) =>
                  setDraft({ ...draft, load_guard: { ...draft.load_guard, ssh_host: e.target.value } })
                }
                className="input-field"
              />
              <input
                type="text"
                placeholder="SSH User"
                value={draft.load_guard.ssh_user}
                onChange={(e) =>
                  setDraft({ ...draft, load_guard: { ...draft.load_guard, ssh_user: e.target.value } })
                }
                className="input-field"
              />
              <input
                type="text"
                placeholder="SSH Key Path (~/.ssh/id_ed25519)"
                value={draft.load_guard.ssh_key_path}
                onChange={(e) =>
                  setDraft({ ...draft, load_guard: { ...draft.load_guard, ssh_key_path: e.target.value } })
                }
                className="input-field"
              />
              <input
                type="password"
                placeholder="SSH Password (optional)"
                value={draft.load_guard.ssh_password}
                onChange={(e) =>
                  setDraft({ ...draft, load_guard: { ...draft.load_guard, ssh_password: e.target.value } })
                }
                className="input-field"
              />
            </div>
          )}

          <button
            onClick={async () => {
              try {
                const res = await api.testLoadGuard(draft.load_guard);
                const loadPart = res.error
                  ? `Load probe error: ${res.error}`
                  : `Load Probe OK -> 1m: ${res.load_1m} | 5m: ${res.load_5m ?? '—'} | Status: ${res.status}`;
                const queuePart = res.immich_queue_status ? ` | Immich Jobs: ${res.immich_queue_status}` : '';
                setTestResult(`${loadPart}${queuePart}`);
              } catch (e: any) {
                setTestResult(`Load probe failed: ${e.message}`);
              }
            }}
            className="btn-secondary"
          >
            Test Load Guard Probe
          </button>
        </div>
      )}

      {/* 4. IMMICH USERS (INTERNAL) */}
      {subTab === 'users' && (
        <div className="space-y-3">
          <div className="flex justify-between items-center">
            <h3 className="text-sm font-semibold text-white">Immich Users (Internal Library Mode)</h3>
            <button
              onClick={() => {
                const nu: ImmichUserConfig = {
                  id: `user-${Date.now().toString().slice(-5)}`,
                  name: 'New User',
                  server_url: 'http://YOUR_IMMICH_SERVER:2283',
                  api_key: '',
                  enabled: true,
                };
                setDraft({ ...draft, immich_users: [...draft.immich_users, nu] });
              }}
              className="btn-secondary text-xs"
            >
              <Plus className="w-3.5 h-3.5" /> Add User
            </button>
          </div>

          {draft.immich_users.map((u, idx) => (
            <div key={u.id} className="glass-card p-4 grid grid-cols-1 md:grid-cols-4 gap-3 items-end text-xs">
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-slate-400">Friendly Name</label>
                  {u.is_admin === true && (
                    <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 text-[10px] font-semibold">
                      Admin
                    </span>
                  )}
                  {u.is_admin === false && (
                    <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700 text-[10px]">
                      Standard User
                    </span>
                  )}
                </div>
                <input
                  type="text"
                  value={u.name}
                  onChange={(e) => {
                    const next = [...draft.immich_users];
                    next[idx] = { ...u, name: e.target.value };
                    setDraft({ ...draft, immich_users: next });
                  }}
                  className="input-field"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Immich Server URL</label>
                <input
                  type="text"
                  value={u.server_url}
                  onChange={(e) => {
                    const next = [...draft.immich_users];
                    next[idx] = { ...u, server_url: e.target.value };
                    setDraft({ ...draft, immich_users: next });
                  }}
                  className="input-field"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Personal API Key</label>
                <input
                  type="password"
                  value={u.api_key}
                  onChange={(e) => {
                    const next = [...draft.immich_users];
                    next[idx] = { ...u, api_key: e.target.value };
                    setDraft({ ...draft, immich_users: next });
                  }}
                  className="input-field"
                />
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={async () => {
                    try {
                      const res = await api.testImmichUser(u);
                      const next = [...draft.immich_users];
                      next[idx] = { ...u, is_admin: Boolean(res.is_admin) };
                      setDraft({ ...draft, immich_users: next });
                      setTestResult(
                        `Connected to ${res.email || res.name} (Immich ${res.server_version}) · Role: ${
                          res.is_admin ? 'Admin' : 'Standard User'
                        }`
                      );
                    } catch (e: any) {
                      setTestResult(`Connection failed for ${u.name}: ${e.message}`);
                    }
                  }}
                  className="btn-secondary"
                >
                  Test Connection
                </button>
                <button
                  onClick={() =>
                    setDraft({
                      ...draft,
                      immich_users: draft.immich_users.filter((_, i) => i !== idx),
                    })
                  }
                  className="p-2 rounded-xl bg-rose-500/10 text-rose-300 hover:bg-rose-500/20"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 5. SAMBA / EXTERNAL SOURCES */}
      {subTab === 'external' && (
        <div className="space-y-3">
          <div className="flex justify-between items-center">
            <h3 className="text-sm font-semibold text-white">External Sources (SMB / Mounted Volumes)</h3>
            <button
              onClick={() => {
                const ns: ExternalSourceConfig = {
                  id: `ext-${Date.now().toString().slice(-5)}`,
                  name: 'New Media Share',
                  source_type: 'volume',
                  volume_path: '/Volumes/Media',
                  smb_host: '',
                  smb_port: 445,
                  smb_share: '',
                  smb_username: '',
                  smb_password: '',
                  smb_base_path: '',
                  exclusions: ['immich_data', '@eaDir', '.Trash', '_ImmichSlim_Trash'],
                  trash_mode: 'mirror_trash',
                  immich_library_id: '',
                  trigger_immich_scan: false,
                  immich_admin_url: '',
                  immich_admin_api_key: '',
                  enabled: true,
                };
                setDraft({ ...draft, external_sources: [...draft.external_sources, ns] });
              }}
              className="btn-secondary text-xs"
            >
              <Plus className="w-3.5 h-3.5" /> Add External Source
            </button>
          </div>

          {draft.external_sources.map((s, idx) => (
            <div key={s.id} className="glass-card p-4 space-y-3 text-xs">
              <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                <div>
                  <label className="text-slate-400 block mb-1">Source Name</label>
                  <input
                    type="text"
                    value={s.name}
                    onChange={(e) => {
                      const next = [...draft.external_sources];
                      next[idx] = { ...s, name: e.target.value };
                      setDraft({ ...draft, external_sources: next });
                    }}
                    className="input-field"
                  />
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Connection Type</label>
                  <select
                    value={s.source_type}
                    onChange={(e) => {
                      const next = [...draft.external_sources];
                      next[idx] = { ...s, source_type: e.target.value as any };
                      setDraft({ ...draft, external_sources: next });
                    }}
                    className="input-field"
                  >
                    <option value="volume">Mounted Volume (/Volumes/...)</option>
                    <option value="smb">Direct Samba (SMB)</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">Original Handling</label>
                  <select
                    value={s.trash_mode}
                    onChange={(e) => {
                      const next = [...draft.external_sources];
                      next[idx] = { ...s, trash_mode: e.target.value as any };
                      setDraft({ ...draft, external_sources: next });
                    }}
                    className="input-field"
                  >
                    <option value="mirror_trash">Move to _ImmichSlim_Trash (Safe Default)</option>
                    <option value="direct_delete">Direct Delete After Verification</option>
                  </select>
                </div>
                <div className="flex items-end gap-2">
                  <button
                    onClick={async () => {
                      try {
                        const res = await api.testExternalSource(s);
                        setTestResult(`Source "${s.name}" OK (${res.top_entries} top-level entries)`);
                      } catch (e: any) {
                        setTestResult(`External test failed: ${e.message}`);
                      }
                    }}
                    className="btn-secondary"
                  >
                    Test &amp; Browse
                  </button>
                  <button
                    onClick={() =>
                      setDraft({
                        ...draft,
                        external_sources: draft.external_sources.filter((_, i) => i !== idx),
                      })
                    }
                    className="p-2 rounded-xl bg-rose-500/10 text-rose-300"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              </div>

              {s.source_type === 'volume' ? (
                <input
                  type="text"
                  placeholder="/Volumes/Photos"
                  value={s.volume_path}
                  onChange={(e) => {
                    const next = [...draft.external_sources];
                    next[idx] = { ...s, volume_path: e.target.value };
                    setDraft({ ...draft, external_sources: next });
                  }}
                  className="input-field"
                />
              ) : (
                <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
                  <input
                    placeholder="SMB Host"
                    value={s.smb_host}
                    onChange={(e) => {
                      const next = [...draft.external_sources];
                      next[idx] = { ...s, smb_host: e.target.value };
                      setDraft({ ...draft, external_sources: next });
                    }}
                    className="input-field"
                  />
                  <input
                    placeholder="Share Name"
                    value={s.smb_share}
                    onChange={(e) => {
                      const next = [...draft.external_sources];
                      next[idx] = { ...s, smb_share: e.target.value };
                      setDraft({ ...draft, external_sources: next });
                    }}
                    className="input-field"
                  />
                  <input
                    placeholder="Base Subpath"
                    value={s.smb_base_path}
                    onChange={(e) => {
                      const next = [...draft.external_sources];
                      next[idx] = { ...s, smb_base_path: e.target.value };
                      setDraft({ ...draft, external_sources: next });
                    }}
                    className="input-field"
                  />
                  <input
                    placeholder="Username"
                    value={s.smb_username}
                    onChange={(e) => {
                      const next = [...draft.external_sources];
                      next[idx] = { ...s, smb_username: e.target.value };
                      setDraft({ ...draft, external_sources: next });
                    }}
                    className="input-field"
                  />
                  <input
                    type="password"
                    placeholder="Password"
                    value={s.smb_password}
                    onChange={(e) => {
                      const next = [...draft.external_sources];
                      next[idx] = { ...s, smb_password: e.target.value };
                      setDraft({ ...draft, external_sources: next });
                    }}
                    className="input-field"
                  />
                </div>
              )}

              <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                <input
                  placeholder="Excluded folders (comma-separated)"
                  value={s.exclusions.join(', ')}
                  onChange={(e) => {
                    const next = [...draft.external_sources];
                    next[idx] = {
                      ...s,
                      exclusions: e.target.value.split(',').map((x) => x.trim()).filter(Boolean),
                    };
                    setDraft({ ...draft, external_sources: next });
                  }}
                  className="input-field"
                />
                <input
                  placeholder="Immich External Library UUID (optional scan)"
                  value={s.immich_library_id}
                  onChange={(e) => {
                    const next = [...draft.external_sources];
                    next[idx] = { ...s, immich_library_id: e.target.value };
                    setDraft({ ...draft, external_sources: next });
                  }}
                  className="input-field"
                />
                <input
                  type="password"
                  placeholder="Immich Admin API Key (for library scan)"
                  value={s.immich_admin_api_key}
                  onChange={(e) => {
                    const next = [...draft.external_sources];
                    next[idx] = { ...s, immich_admin_api_key: e.target.value };
                    setDraft({ ...draft, external_sources: next });
                  }}
                  className="input-field"
                />
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 6. NOTIFICATIONS & SCHEDULE GENERATOR */}
      {subTab === 'notifications' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
          <div className="glass-card p-5 space-y-3">
            <h3 className="text-sm font-semibold text-white">Webhook Notifications (Home Assistant / Discord / ntfy)</h3>
            <label className="flex items-center gap-2 text-slate-200">
              <input
                type="checkbox"
                checked={draft.notifications.webhook_enabled}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    notifications: { ...draft.notifications, webhook_enabled: e.target.checked },
                  })
                }
              />
              Enable Webhook Notifications
            </label>
            <input
              type="text"
              placeholder="http://homeassistant.local:8123/api/webhook/immichslim"
              value={draft.notifications.webhook_url}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  notifications: { ...draft.notifications, webhook_url: e.target.value },
                })
              }
              className="input-field"
            />
          </div>

          <div className="glass-card p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <CalendarClock className="w-4 h-4 text-indigo-400" /> macOS launchd / Cron Schedule Generator
              </h3>
              <button
                onClick={async () => {
                  const res = await api.generateSchedule({
                    mode: 'internal',
                    profile_id: draft.app.active_profile_id,
                    hour: schedHour,
                    minute: schedMin,
                  });
                  setScheduleOut(res);
                }}
                className="btn-secondary"
              >
                Generate Schedule
              </button>
            </div>
            <div className="flex items-center gap-3">
              <label className="text-slate-400">Daily Time:</label>
              <input
                type="number"
                min={0}
                max={23}
                value={schedHour}
                onChange={(e) => setSchedHour(Number(e.target.value))}
                className="input-field w-20"
              />
              <span>:</span>
              <input
                type="number"
                min={0}
                max={59}
                value={schedMin}
                onChange={(e) => setSchedMin(Number(e.target.value))}
                className="input-field w-20"
              />
            </div>
            {scheduleOut && (
              <div className="space-y-2">
                <pre className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 overflow-x-auto text-[10px] text-emerald-300">
                  {scheduleOut.cron_line}
                </pre>
                <pre className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 overflow-x-auto max-h-40 text-[10px] text-slate-300">
                  {scheduleOut.launchd_plist}
                </pre>
              </div>
            )}
          </div>
        </div>
      )}

      {/* 7. ACCOUNT & SECURITY */}
      {subTab === 'auth' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
          <div className="glass-card p-5 space-y-4">
            <h3 className="text-sm font-semibold text-white">Authentication Policy</h3>
            <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
              <input
                type="checkbox"
                checked={draft.auth.enabled}
                onChange={(e) =>
                  setDraft({ ...draft, auth: { ...draft.auth, enabled: e.target.checked } })
                }
              />
              Require sign-in for Web GUI &amp; REST/WebSocket APIs
            </label>
            <div>
              <label className="text-slate-400 block mb-1">Session Lifetime (Hours)</label>
              <input
                type="number"
                min={1}
                max={8760}
                value={draft.auth.session_ttl_hours}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    auth: { ...draft.auth, session_ttl_hours: Number(e.target.value) },
                  })
                }
                className="input-field w-40"
              />
            </div>
            <p className="text-[11px] text-slate-400">
              Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes in <code>./data/config.yaml</code>. Sessions use HttpOnly HMAC-SHA256 cookies.
            </p>
          </div>

          <div className="glass-card p-5 space-y-3">
            <h3 className="text-sm font-semibold text-white">Update Username &amp; Password</h3>
            <div>
              <label className="text-slate-400 block mb-1">Current Password</label>
              <input
                type="password"
                value={currPass}
                onChange={(e) => setCurrPass(e.target.value)}
                className="input-field"
                placeholder="Enter current password"
              />
            </div>
            <div>
              <label className="text-slate-400 block mb-1">Username</label>
              <input
                type="text"
                value={newUsername}
                onChange={(e) => setNewUsername(e.target.value)}
                className="input-field"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="text-slate-400 block mb-1">New Password (optional)</label>
                <input
                  type="password"
                  value={newPass}
                  onChange={(e) => setNewPass(e.target.value)}
                  className="input-field"
                  placeholder="Leave blank to keep"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Confirm New Password</label>
                <input
                  type="password"
                  value={confirmPass}
                  onChange={(e) => setConfirmPass(e.target.value)}
                  className="input-field"
                />
              </div>
            </div>
            {authMsg && <div className="text-emerald-300">{authMsg}</div>}
            <button
              onClick={async () => {
                setAuthMsg('');
                if (newPass && newPass !== confirmPass) {
                  setAuthMsg('Error: New password and confirmation do not match');
                  return;
                }
                try {
                  const res = await api.changeCredentials({
                    current_password: currPass,
                    new_username: newUsername,
                    new_password: newPass || undefined,
                  });
                  setCurrPass('');
                  setNewPass('');
                  setConfirmPass('');
                  setAuthMsg(`Updated credentials for "${res.username}"`);
                  onAuthChanged?.({
                    username: res.username,
                    is_default_password: res.is_default_password,
                  });
                } catch (err: any) {
                  setAuthMsg(`Error: ${err.message}`);
                }
              }}
              className="btn-primary"
            >
              <Save className="w-3.5 h-3.5" /> Update Credentials
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
