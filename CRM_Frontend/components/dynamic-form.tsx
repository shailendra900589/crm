"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Input } from "@/components/ui";
import { SearchableSelect } from "@/components/searchable-select";
import { api, fileUrl, type GeoLocationPayload, type UploadedFormFileResponse } from "@/lib/api";
import { captureBrowserLocation, formatCoordPair, rememberGeoLocation } from "@/lib/geo";
import { cn } from "@/lib/utils";
import type { FormField } from "@/lib/api";
import {
  getFieldPlaceholder,
  getFileAcceptConfig,
  getInputType,
  isFullWidthField,
  validateFileSelection,
} from "@/lib/form-fields";
import { activeOptionCaptures, getVisibleFields, shouldEndFormEarly, validateAnsweredFields, withOptionAnswer } from "@/lib/form-rules";
import {
  hasWizardSteps,
  splitSchemaIntoSteps,
} from "@/lib/form-steps";
import { Camera, ChevronLeft, ChevronRight, MapPin, Upload, X } from "lucide-react";

export const formInputCls =
  "h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-800 outline-none transition placeholder:text-slate-400 focus:border-blue-400 focus:ring-2 focus:ring-blue-500/15 disabled:cursor-not-allowed disabled:bg-slate-50 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100 dark:placeholder:text-slate-500 dark:focus:border-blue-400/50 dark:disabled:bg-slate-900";

export const formTextareaCls =
  "w-full rounded-lg border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-800 outline-none transition placeholder:text-slate-400 focus:border-blue-400 focus:ring-2 focus:ring-blue-500/15 disabled:cursor-not-allowed disabled:bg-slate-50 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100 dark:placeholder:text-slate-500 dark:focus:border-blue-400/50 dark:disabled:bg-slate-900";

export function FormLabel({ children, required, help }: { children: React.ReactNode; required?: boolean; help?: string }) {
  return (
    <div className="mb-1.5">
      <label className="block text-[13px] font-semibold text-slate-700 dark:text-slate-300">
        {children}
        {required && <span className="text-rose-500"> *</span>}
      </label>
      {help && <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">{help}</p>}
    </div>
  );
}

export function DynamicForm({
  schema,
  values,
  onChange,
  readOnly,
  layout = "grid",
  leadId,
  projectId,
  ensureLeadId,
  onSubmit,
  submitLabel = "Submit",
  submitting = false,
}: {
  schema: FormField[];
  values: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
  readOnly?: boolean;
  layout?: "grid" | "stack";
  leadId?: number;
  projectId?: number;
  /** Create/resolve a lead before file upload (Fresh Direct fallback). */
  ensureLeadId?: () => Promise<number>;
  /** When set, wizard last step shows this action (multi-panel forms). */
  onSubmit?: () => void;
  submitLabel?: string;
  submitting?: boolean;
}) {
  useEffect(() => {
    if (!readOnly) {
      void captureBrowserLocation();
    }
  }, [readOnly]);

  if (!schema?.length) {
    return (
      <div className="rounded-xl border border-dashed border-slate-200 px-4 py-8 text-center dark:border-slate-700">
        <p className="text-sm text-slate-400">No questions in this form yet.</p>
      </div>
    );
  }

  if (hasWizardSteps(schema)) {
    return (
      <WizardForm
        schema={schema}
        values={values}
        onChange={onChange}
        readOnly={readOnly}
        layout={layout}
        leadId={leadId}
        projectId={projectId}
        ensureLeadId={ensureLeadId}
        onSubmit={onSubmit}
        submitLabel={submitLabel}
        submitting={submitting}
      />
    );
  }

  const visible = getVisibleFields(schema, values).filter((f) => f.type !== "step_break");

  return (
    <FormFieldsBlock
      fields={visible}
      values={values}
      onChange={onChange}
      readOnly={readOnly}
      layout={layout}
      leadId={leadId}
      projectId={projectId}
      ensureLeadId={ensureLeadId}
    />
  );
}

function WizardForm({
  schema,
  values,
  onChange,
  readOnly,
  layout,
  leadId,
  projectId,
  ensureLeadId,
  onSubmit,
  submitLabel,
  submitting,
}: {
  schema: FormField[];
  values: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
  readOnly?: boolean;
  layout: "grid" | "stack";
  leadId?: number;
  projectId?: number;
  ensureLeadId?: () => Promise<number>;
  onSubmit?: () => void;
  submitLabel: string;
  submitting?: boolean;
}) {
  const steps = useMemo(() => splitSchemaIntoSteps(schema), [schema]);
  const visibleIds = useMemo(
    () => new Set(getVisibleFields(schema, values).map((f) => f.field_id)),
    [schema, values],
  );
  const [stepIdx, setStepIdx] = useState(0);
  const [errors, setErrors] = useState<string[]>([]);
  const step = steps[stepIdx] ?? steps[0];
  const stepFields = (step?.fields || []).filter((f) => visibleIds.has(f.field_id));
  const endEarly = shouldEndFormEarly(schema, values, stepIdx, steps.length);
  const isLast = endEarly || stepIdx >= steps.length - 1;

  useEffect(() => {
    if (stepIdx > steps.length - 1) setStepIdx(Math.max(0, steps.length - 1));
  }, [stepIdx, steps.length]);

  const goNext = () => {
    const stepErrors = validateAnsweredFields(stepFields, values);
    if (stepErrors.length) {
      setErrors(stepErrors);
      return;
    }
    setErrors([]);
    setStepIdx((i) => Math.min(i + 1, steps.length - 1));
  };

  const goBack = () => {
    setErrors([]);
    setStepIdx((i) => Math.max(i - 1, 0));
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        {steps.map((s, i) => (
          <button
            key={s.id}
            type="button"
            disabled={readOnly || i > stepIdx}
            onClick={() => {
              if (i <= stepIdx) {
                setErrors([]);
                setStepIdx(i);
              }
            }}
            className={cn(
              "flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-semibold transition",
              i === stepIdx
                ? "border-blue-500 bg-blue-50 text-blue-800 dark:border-blue-400/50 dark:bg-blue-500/15 dark:text-blue-200"
                : i < stepIdx
                  ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-200"
                  : "border-slate-200 bg-white text-slate-400 dark:border-slate-700 dark:bg-slate-900",
            )}
          >
            <span
              className={cn(
                "flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-bold",
                i === stepIdx ? "bg-blue-600 text-white" : i < stepIdx ? "bg-emerald-600 text-white" : "bg-slate-200 text-slate-500 dark:bg-slate-700",
              )}
            >
              {i + 1}
            </span>
            <span className="max-w-[120px] truncate sm:max-w-none">{s.title || `Step ${i + 1}`}</span>
          </button>
        ))}
      </div>

      <div className="rounded-xl border border-slate-200 bg-slate-50/50 p-4 dark:border-slate-700 dark:bg-slate-900/40 sm:p-5">
        {step.title && (
          <div className="mb-4 border-b border-slate-200 pb-3 dark:border-slate-700">
            <p className="text-xs font-bold uppercase tracking-wider text-blue-600 dark:text-blue-300">
              Step {stepIdx + 1} of {steps.length}
              {endEarly && stepIdx < steps.length - 1 ? " · Ending here" : ""}
            </p>
          </div>
        )}

        <FormFieldsBlock
          fields={stepFields}
          values={values}
          onChange={onChange}
          readOnly={readOnly}
          layout={layout}
          leadId={leadId}
          projectId={projectId}
          ensureLeadId={ensureLeadId}
        />

        {errors.length > 0 && (
          <ul className="mt-4 space-y-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200">
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        )}

        {!readOnly && (
          <div className="mt-5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-4 dark:border-slate-700">
            <button
              type="button"
              onClick={goBack}
              disabled={stepIdx === 0}
              className={cn(
                "inline-flex items-center gap-1 rounded-lg border px-3 py-2 text-sm font-semibold transition",
                stepIdx === 0
                  ? "cursor-not-allowed border-slate-100 text-slate-300 dark:border-slate-800 dark:text-slate-600"
                  : "border-slate-200 text-slate-700 hover:bg-slate-100 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800",
              )}
            >
              <ChevronLeft className="h-4 w-4" />
              Back
            </button>
            {isLast ? (
              onSubmit ? (
                <button
                  type="button"
                  onClick={() => {
                    const stepErrors = validateAnsweredFields(stepFields, values);
                    if (stepErrors.length) {
                      setErrors(stepErrors);
                      return;
                    }
                    setErrors([]);
                    onSubmit();
                  }}
                  disabled={submitting}
                  className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-60"
                >
                  {submitting ? "Submitting…" : submitLabel}
                </button>
              ) : null
            ) : (
              <button
                type="button"
                onClick={goNext}
                className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700"
              >
                Next
                <ChevronRight className="h-4 w-4" />
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function FormFieldsBlock({
  fields,
  values,
  onChange,
  readOnly,
  layout,
  leadId,
  projectId,
  ensureLeadId,
}: {
  fields: FormField[];
  values: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
  readOnly?: boolean;
  layout: "grid" | "stack";
  leadId?: number;
  projectId?: number;
  ensureLeadId?: () => Promise<number>;
}) {
  if (!fields.length) {
    return <p className="text-sm text-slate-400">No fields in this step.</p>;
  }

  const set = (id: string, val: unknown) => onChange({ ...values, [id]: val });

  return (
    <div className={cn(layout === "grid" ? "grid grid-cols-1 gap-x-4 gap-y-4 sm:grid-cols-2" : "space-y-4")}>
      {fields.map((f) => (
        <div
          key={f.field_id}
          className={cn(layout === "grid" && isFullWidthField(f.type) && "sm:col-span-2")}
        >
          <FormLabel required={f.required} help={f.help_text}>{f.label}</FormLabel>

          {f.type === "dropdown" ? (
            <SearchableSelect
              value={String(values[f.field_id] || "")}
              onChange={(val) => onChange(withOptionAnswer(f, values, val))}
              disabled={readOnly}
              placeholder={getFieldPlaceholder(f) || "Select an option"}
              searchPlaceholder={`Search ${f.label.toLowerCase()}...`}
              options={(f.options || []).map((o) => ({ value: o, label: o }))}
            />
          ) : f.type === "radio" ? (
            <div className="flex flex-wrap gap-2">
              {(f.options || []).map((o) => (
                <label
                  key={o}
                  className={cn(
                    "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm transition",
                    values[f.field_id] === o
                      ? "border-blue-400 bg-blue-50 text-blue-900 dark:border-blue-400/50 dark:bg-blue-500/15 dark:text-blue-200"
                      : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-300",
                  )}
                >
                  <input
                    type="radio"
                    name={f.field_id}
                    disabled={readOnly}
                    checked={values[f.field_id] === o}
                    onChange={() => onChange(withOptionAnswer(f, values, o))}
                    className="h-3.5 w-3.5 border-slate-300 text-blue-600 focus:ring-blue-500"
                  />
                  <span className="font-medium">{o}</span>
                </label>
              ))}
            </div>
          ) : f.type === "multiselect" ? (
            <div className="grid gap-2 sm:grid-cols-2">
              {(f.options || []).map((o) => {
                const selected = Array.isArray(values[f.field_id]) ? (values[f.field_id] as string[]) : [];
                const checked = selected.includes(o);
                return (
                  <label
                    key={o}
                    className={cn(
                      "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm transition",
                      checked
                        ? "border-blue-400 bg-blue-50 text-blue-900 dark:border-blue-400/50 dark:bg-blue-500/15 dark:text-blue-200"
                        : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-300",
                    )}
                  >
                    <input
                      type="checkbox"
                      disabled={readOnly}
                      checked={checked}
                      onChange={(e) => {
                        const next = e.target.checked ? [...selected, o] : selected.filter((x) => x !== o);
                        onChange(withOptionAnswer(f, values, next));
                      }}
                      className="h-3.5 w-3.5 rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                    />
                    <span className="font-medium">{o}</span>
                  </label>
                );
              })}
            </div>
          ) : f.type === "textarea" ? (
            <textarea
              className={formTextareaCls}
              rows={3}
              disabled={readOnly}
              placeholder={getFieldPlaceholder(f)}
              value={String(values[f.field_id] || "")}
              onChange={(e) => set(f.field_id, e.target.value)}
            />
          ) : f.type === "file" ? (
            <FileUploadField
              field={f}
              value={values[f.field_id]}
              readOnly={readOnly}
              leadId={leadId}
              projectId={projectId}
              ensureLeadId={ensureLeadId}
              onChange={(val) => set(f.field_id, val)}
            />
          ) : f.type === "currency" ? (
            <div className="relative">
              <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm font-semibold text-slate-400">₹</span>
              <Input
                className={cn(formInputCls, "pl-7")}
                disabled={readOnly}
                placeholder={getFieldPlaceholder(f)}
                type="number"
                min={f.min !== undefined ? f.min : 0}
                max={f.max !== undefined ? f.max : undefined}
                step="0.01"
                value={String(values[f.field_id] ?? "")}
                onChange={(e) => set(f.field_id, e.target.value)}
              />
            </div>
          ) : (
            <Input
              className={formInputCls}
              disabled={readOnly}
              placeholder={getFieldPlaceholder(f)}
              type={getInputType(f)}
              min={(f.type === "number" || f.type === "currency") && f.min !== undefined ? f.min : undefined}
              max={(f.type === "number" || f.type === "currency") && f.max !== undefined ? f.max : undefined}
              value={String(values[f.field_id] || "")}
              onChange={(e) => set(f.field_id, e.target.value)}
            />
          )}
          <OptionCaptureFields field={f} values={values} readOnly={readOnly} onChange={onChange} />
        </div>
      ))}
    </div>
  );
}

function OptionCaptureFields({
  field,
  values,
  readOnly,
  onChange,
}: {
  field: FormField;
  values: Record<string, unknown>;
  readOnly?: boolean;
  onChange: (v: Record<string, unknown>) => void;
}) {
  const captures = activeOptionCaptures(field, values);
  if (!captures.length) return null;
  return (
    <div className="mt-3 space-y-3">
      {captures.map((cap) => (
        <div
          key={cap.key}
          className="rounded-lg border border-blue-200 bg-blue-50/70 p-3 dark:border-blue-400/30 dark:bg-blue-500/10"
        >
          <FormLabel required={cap.required}>{cap.label}</FormLabel>
          <Input
            className={cn(formInputCls, "[color-scheme:light] dark:[color-scheme:dark]")}
            type={cap.kind === "datetime" ? "datetime-local" : "date"}
            disabled={readOnly}
            value={String(values[cap.key] || "")}
            onChange={(e) => onChange({ ...values, [cap.key]: e.target.value })}
          />
        </div>
      ))}
    </div>
  );
}

function FileUploadField({
  field,
  value,
  readOnly,
  leadId,
  projectId,
  ensureLeadId,
  onChange,
}: {
  field: FormField;
  value: unknown;
  readOnly?: boolean;
  leadId?: number;
  projectId?: number;
  ensureLeadId?: () => Promise<number>;
  onChange: (val: string) => void;
}) {
  const config = getFileAcceptConfig(field);
  const maxMb = field.max_file_mb || 10;
  const liveCameraOnly = !!field.live_camera_only;
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);
  const [capturedLoc, setCapturedLoc] = useState<GeoLocationPayload | null>(null);
  const [cameraOpen, setCameraOpen] = useState(false);
  const [camError, setCamError] = useState("");
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const fallbackInputRef = useRef<HTMLInputElement | null>(null);

  const displayUrl = typeof value === "string" ? fileUrl(value) : null;
  const displayName = typeof value === "string" ? (displayUrl ? value.split("/").pop()?.split("?")[0] : value) : "";
  const isImageUrl = typeof displayUrl === "string" && /\.(jpg|jpeg|png|webp|gif|heic)(\?|$)/i.test(displayUrl);

  const stopCamera = () => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
  };

  useEffect(() => {
    return () => stopCamera();
  }, []);

  const handleFile = async (file: File, captureMode: "camera" | "file" = "file") => {
    if (file.size > maxMb * 1024 * 1024) {
      setError(`File must be under ${maxMb}MB`);
      return;
    }
    const typeErr = validateFileSelection(file.name, field);
    if (typeErr) {
      setError(typeErr);
      return;
    }
    setError("");
    setUploading(true);
    try {
      const gps = captureMode === "camera" || liveCameraOnly ? await captureBrowserLocation({ forceFresh: true }) : null;
      const cleanGeo =
        captureMode === "camera" || liveCameraOnly
          ? {
              ...(gps || {}),
              capture_mode: "camera" as const,
            }
          : undefined;

      let result: UploadedFormFileResponse;
      if (leadId) {
        result = await api.uploadFormFile(leadId, field.field_id, file, cleanGeo);
      } else if (projectId) {
        result = await api.uploadTempFormFile(projectId, field.field_id, file, cleanGeo);
      } else if (ensureLeadId) {
        const id = await ensureLeadId();
        result = await api.uploadFormFile(id, field.field_id, file, cleanGeo);
      } else {
        setError("Select project / lead before uploading");
        return;
      }
      if (result.location) {
        setCapturedLoc(result.location);
        rememberGeoLocation(result.location);
      } else if (gps) {
        setCapturedLoc(gps);
      }
      onChange(result.url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const openWebcam = async () => {
    setError("");
    setCamError("");
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      fallbackInputRef.current?.click();
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 960 } },
        audio: false,
      });
      streamRef.current = stream;
      setCameraOpen(true);
      setTimeout(() => {
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          void videoRef.current.play().catch(() => {});
        }
      }, 60);
    } catch {
      fallbackInputRef.current?.click();
    }
  };

  const snapWebcamPhoto = async () => {
    const video = videoRef.current;
    if (!video) return;
    const w = video.videoWidth || 1280;
    const h = video.videoHeight || 720;
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(video, 0, 0, w, h);
    stopCamera();
    setCameraOpen(false);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
    if (!blob) {
      setError("Could not capture camera image");
      return;
    }
    const file = new File([blob], `live_photo_${Date.now()}.jpg`, { type: "image/jpeg" });
    await handleFile(file, "camera");
  };

  return (
    <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/50 px-4 py-5 text-center dark:border-slate-600 dark:bg-slate-950/50">
      {liveCameraOnly ? (
        <Camera className="mx-auto h-7 w-7 text-sky-500" />
      ) : (
        <UploadIcon />
      )}
      <p className="mt-2 text-sm font-medium text-slate-600 dark:text-slate-300">
        {liveCameraOnly ? "Live Camera Photo (with GPS stamp)" : "Upload file"}
      </p>
      <p className="mt-0.5 text-xs text-slate-400">
        {liveCameraOnly ? "Camera photo only — latitude, longitude & location stamped in corner" : `${config.hint} · max ${maxMb}MB`}
      </p>

      {!readOnly && (
        <div className="mt-3 flex flex-wrap items-center justify-center gap-2">
          {liveCameraOnly ? (
            <>
              <button
                type="button"
                disabled={uploading}
                onClick={() => void openWebcam()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white shadow-sm hover:bg-sky-700 disabled:opacity-60"
              >
                <Camera className="h-3.5 w-3.5" />
                {uploading ? "Stamping & uploading…" : value ? "Retake Live Photo" : "Capture Live Photo"}
              </button>
              <input
                ref={fallbackInputRef}
                type="file"
                accept="image/*"
                capture="environment"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (file) void handleFile(file, "camera");
                }}
              />
            </>
          ) : (
            <>
              <Input
                type="file"
                accept={config.accept}
                disabled={uploading}
                className="mx-auto max-w-xs text-xs"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) void handleFile(file, "file");
                }}
              />
              {(config.id === "image" || config.id === "any") && (
                <button
                  type="button"
                  disabled={uploading}
                  onClick={() => void openWebcam()}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
                >
                  <Camera className="h-3.5 w-3.5 text-sky-500" />
                  Live camera
                </button>
              )}
              <input
                ref={fallbackInputRef}
                type="file"
                accept="image/*"
                capture="environment"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (file) void handleFile(file, "camera");
                }}
              />
            </>
          )}
        </div>
      )}

      {uploading && (
        <p className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-blue-600 dark:text-blue-300">
          <Upload className="h-3 w-3 animate-pulse" /> Capturing GPS &amp; uploading…
        </p>
      )}
      {error && <p className="mt-2 text-xs text-rose-500">{error}</p>}

      {displayUrl && !uploading && (
        <div className="mt-3 flex flex-col items-center gap-1.5">
          {isImageUrl && (
            <a href={displayUrl} target="_blank" rel="noreferrer" className="overflow-hidden rounded-xl border border-slate-200 dark:border-slate-700">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={displayUrl} alt={field.label} className="max-h-48 w-auto max-w-full object-contain" />
            </a>
          )}
          <p className="text-xs font-medium text-blue-600 dark:text-blue-300">{displayName}</p>
          {capturedLoc && (
            <p className="inline-flex items-center gap-1 rounded-full bg-sky-500/10 px-2.5 py-0.5 text-[11px] font-medium text-sky-600 dark:text-sky-300">
              <MapPin className="h-3 w-3" />
              {formatCoordPair(capturedLoc.latitude, capturedLoc.longitude)}
              {capturedLoc.address ? ` · ${capturedLoc.address}` : ""}
            </p>
          )}
          <a href={displayUrl} target="_blank" rel="noreferrer" className="text-xs text-blue-600 hover:underline dark:text-blue-300">
            View uploaded {isImageUrl ? "photo" : "file"}
          </a>
        </div>
      )}

      {cameraOpen && (
        <div className="fixed inset-0 z-[70] flex items-center justify-center bg-slate-950/80 p-4" onClick={() => { stopCamera(); setCameraOpen(false); }}>
          <div className="w-full max-w-md overflow-hidden rounded-2xl border border-slate-700 bg-slate-900 text-left shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3 text-slate-100">
              <div className="flex items-center gap-2">
                <Camera className="h-4 w-4 text-sky-400" />
                <span className="text-sm font-bold">Live Camera Capture</span>
              </div>
              <button type="button" onClick={() => { stopCamera(); setCameraOpen(false); }} className="rounded-lg p-1 text-slate-400 hover:bg-slate-800">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="bg-black">
              <video ref={videoRef} playsInline muted className="max-h-[60vh] w-full object-contain" />
            </div>
            {camError && <p className="px-4 py-2 text-xs text-rose-400">{camError}</p>}
            <div className="flex items-center justify-between gap-2 border-t border-slate-800 px-4 py-3">
              <button
                type="button"
                onClick={() => {
                  stopCamera();
                  setCameraOpen(false);
                  fallbackInputRef.current?.click();
                }}
                className="rounded-lg border border-slate-700 px-3 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800"
              >
                Use device camera app
              </button>
              <button
                type="button"
                onClick={() => void snapWebcamPhoto()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-sky-400"
              >
                <Camera className="h-4 w-4" />
                Capture &amp; Stamp GPS
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function UploadIcon() {
  return (
    <svg className="mx-auto h-7 w-7 text-slate-300 dark:text-slate-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
    </svg>
  );
}
