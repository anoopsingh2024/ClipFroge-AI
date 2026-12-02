import { Router, Request, Response } from 'express';
import path from 'path';
import fs from 'fs';
import { createHash, randomUUID } from 'crypto';
import { execFile, spawn, ChildProcessByStdio } from 'child_process';
import { promisify } from 'util';
import { Readable } from 'stream';

const router = Router();
const execFileAsync = promisify(execFile);
const BASE_DIR = path.resolve(__dirname, '../..');
const STORAGE_DIR = path.resolve(
  process.env.CLIPFORGE_MOVIE_MAKER_DIR || path.join(BASE_DIR, 'movie-maker-data')
);
const UPLOAD_DIR = path.join(STORAGE_DIR, 'uploads');
const JOB_DIR = path.join(STORAGE_DIR, 'jobs');
const OUTPUT_DIR = path.join(STORAGE_DIR, 'outputs');
const AI_SCRIPT = path.join(BASE_DIR, 'ai_engine', 'movie_maker.py');
const MAX_FILE_SIZE = 6 * 1024 * 1024 * 1024;
const CHUNK_SIZE = 8 * 1024 * 1024;
const MAX_ACTIVE_JOBS = Math.max(
  1,
  Math.min(2, Number(process.env.CLIPFORGE_MOVIE_MAKER_CONCURRENCY) || 1)
);
const UPLOAD_TTL_MS = 24 * 60 * 60 * 1000;
const JOB_TTL_MS = 7 * 24 * 60 * 60 * 1000;
const OUTPUT_TTL_MS = 20 * 60 * 1000;
const ALLOWED_EXTENSIONS = new Set(['.mp4', '.mov', '.mkv', '.webm', '.avi']);
const PYTHON = process.env.CLIPFORGE_PYTHON ||
  (process.platform === 'win32'
    ? path.join(BASE_DIR, 'ai-venv', 'Scripts', 'python.exe')
    : path.join(BASE_DIR, 'ai-venv', 'bin', 'python'));
const FFMPEG = process.env.CLIPFORGE_FFMPEG ||
  (process.platform === 'win32' ? 'C:\\ffmpeg\\bin\\ffmpeg.exe' : '/usr/bin/ffmpeg');
const FFPROBE = process.env.CLIPFORGE_FFPROBE ||
  (process.platform === 'win32' ? 'C:\\ffmpeg\\bin\\ffprobe.exe' : '/usr/bin/ffprobe');

type UploadStatus = 'uploading' | 'completed';
type JobStatus = 'queued' | 'processing' | 'completed' | 'failed';
type AnalysisMode = 'fast_visual' | 'transcript_aware';
type EditingStyle = 'clean' | 'cinematic' | 'social';

interface UploadRecord {
  id: string;
  originalName: string;
  extension: string;
  size: number;
  mimeType: string;
  chunkSize: number;
  status: UploadStatus;
  createdAt: number;
  updatedAt: number;
  chunks: Record<string, { size: number; sha256: string }>;
}

interface MovieJob {
  id: string;
  uploadId: string;
  inputPath: string;
  outputPath: string;
  durationMinutes: 10 | 15;
  quality: 'standard' | 'high';
  audioMode: 'original' | 'muted' | 'licensed-music';
  analysisMode?: AnalysisMode;
  editingStyle?: EditingStyle;
  copyrightSafe: boolean;
  status: JobStatus;
  stage: string;
  progress: number;
  createdAt: number;
  updatedAt: number;
  completedAt?: number;
  error?: string;
  result?: Record<string, unknown>;
}

const uploadLocks = new Map<string, Promise<unknown>>();
const children = new Map<string, ChildProcessByStdio<null, Readable, Readable>>();
const jobWrites = new Map<string, Promise<void>>();
let pumpingQueue = false;
let startupRecovery: Promise<void> = Promise.resolve();

fs.mkdirSync(UPLOAD_DIR, { recursive: true });
fs.mkdirSync(JOB_DIR, { recursive: true });
fs.mkdirSync(OUTPUT_DIR, { recursive: true });

function isId(value: unknown): value is string {
  return typeof value === 'string' &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value);
}

function metadataPath(id: string): string {
  return path.join(UPLOAD_DIR, `${id}.json`);
}

function dataPath(id: string): string {
  return path.join(UPLOAD_DIR, `${id}.part`);
}

function jobPath(id: string): string {
  return path.join(JOB_DIR, `${id}.json`);
}

async function writeJsonAtomic(filePath: string, value: unknown): Promise<void> {
  const temporary = `${filePath}.${randomUUID()}.tmp`;
  await fs.promises.writeFile(temporary, JSON.stringify(value), { mode: 0o600 });
  await fs.promises.rename(temporary, filePath);
}

async function readUpload(id: string): Promise<UploadRecord | null> {
  try {
    const record = JSON.parse(await fs.promises.readFile(metadataPath(id), 'utf8')) as UploadRecord;
    if (record.id !== id || !record.chunks || typeof record.chunks !== 'object') {
      throw new Error('Invalid upload metadata.');
    }
    return record;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return null;
    throw error;
  }
}

async function readJob(id: string): Promise<MovieJob | null> {
  try {
    const job = JSON.parse(await fs.promises.readFile(jobPath(id), 'utf8')) as MovieJob;
    if (
      job.id !== id ||
      !isId(job.uploadId) ||
      job.inputPath !== dataPath(job.uploadId) ||
      job.outputPath !== path.join(OUTPUT_DIR, `${id}.mp4`)
    ) {
      throw new Error('Invalid job metadata.');
    }
    return job;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return null;
    throw error;
  }
}

async function withUploadLock<T>(id: string, action: () => Promise<T>): Promise<T> {
  const previous = uploadLocks.get(id) || Promise.resolve();
  const current = previous.catch(() => undefined).then(action);
  uploadLocks.set(id, current);
  try {
    return await current;
  } finally {
    if (uploadLocks.get(id) === current) uploadLocks.delete(id);
  }
}

function safeOriginalName(value: unknown): { name: string; extension: string } | null {
  if (typeof value !== 'string' || value.length > 255) return null;
  const name = path.basename(value).replace(/[\u0000-\u001f]/g, '').trim();
  const extension = path.extname(name).toLowerCase();
  if (!name || !ALLOWED_EXTENSIONS.has(extension)) return null;
  return { name, extension };
}

function safeError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function completedOutputExpiresAt(job: MovieJob): number {
  return (job.completedAt || job.updatedAt) + OUTPUT_TTL_MS;
}

async function removeExpiredMovieJob(job: MovieJob): Promise<void> {
  await Promise.all([
    fs.promises.unlink(jobPath(job.id)).catch(() => undefined),
    fs.promises.unlink(job.outputPath).catch(() => undefined),
    fs.promises.rm(path.join(OUTPUT_DIR, `.${job.id}-work`), { recursive: true, force: true }),
    fs.promises.unlink(path.join(UPLOAD_DIR, `.${job.uploadId}.analysis.json`)).catch(() => undefined),
    fs.promises.unlink(path.join(UPLOAD_DIR, `.${job.uploadId}.analysis.npz`)).catch(() => undefined)
  ]);
}

async function persistJob(job: MovieJob): Promise<void> {
  job.updatedAt = Date.now();
  const previous = jobWrites.get(job.id) || Promise.resolve();
  const current = previous.catch(() => undefined).then(() => writeJsonAtomic(jobPath(job.id), job));
  jobWrites.set(job.id, current);
  try {
    await current;
  } finally {
    if (jobWrites.get(job.id) === current) jobWrites.delete(job.id);
  }
}

function parseProgressLine(job: MovieJob, line: string): void {
  const prefix = 'CLIPFORGE_PROGRESS:';
  if (!line.startsWith(prefix)) return;
  try {
    const update = JSON.parse(line.slice(prefix.length)) as {
      stage?: string;
      progress?: number;
    };
    if (typeof update.stage === 'string') job.stage = update.stage.slice(0, 100);
    if (typeof update.progress === 'number' && Number.isFinite(update.progress)) {
      job.progress = Math.max(job.progress, Math.min(99, Math.floor(update.progress)));
    }
    void persistJob(job).catch(error =>
      console.error('[MOVIE MAKER] Unable to persist job progress:', safeError(error))
    );
  } catch {
    console.warn('[MOVIE MAKER] Ignoring malformed progress update.');
  }
}

async function startJob(job: MovieJob): Promise<void> {
  job.status = 'processing';
  job.stage = 'Starting analysis';
  job.progress = Math.max(job.progress, 1);
  await persistJob(job);

  const args = [
    AI_SCRIPT,
    '--input', job.inputPath,
    '--output', job.outputPath,
    '--duration-minutes', String(job.durationMinutes),
    '--quality', job.quality,
    '--audio-mode', job.audioMode,
    '--analysis-mode', job.analysisMode || 'fast_visual',
    '--editing-style', job.editingStyle || 'clean',
    '--ffmpeg', FFMPEG,
    '--ffprobe', FFPROBE
  ];
  const child = spawn(PYTHON, args, { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
  children.set(job.id, child);
  let stdout = '';
  let stderrTail = '';
  let stderrBuffer = '';

  child.stdout.on('data', chunk => {
    stdout += chunk.toString();
    if (stdout.length > 1024 * 1024) stdout = stdout.slice(-1024 * 1024);
  });
  child.stderr.on('data', chunk => {
    const text = chunk.toString();
    stderrTail = (stderrTail + text).slice(-20_000);
    stderrBuffer += text;
    const lines = stderrBuffer.split(/\r?\n/);
    stderrBuffer = lines.pop() || '';
    for (const line of lines) parseProgressLine(job, line);
  });
  child.on('error', error => {
    children.delete(job.id);
    job.status = 'failed';
    job.stage = 'Failed';
    job.error = `Unable to start AI processing: ${safeError(error)}`;
    void persistJob(job).finally(() => void pumpQueue());
  });
  child.on('close', code => {
    children.delete(job.id);
    if (job.status === 'failed') return;
    try {
      const output = stdout.trim();
      if (!output) {
        const details = stderrTail.trim();
        throw new Error(
          details
            ? `AI engine exited with code ${code ?? 'unknown'} without returning JSON. ${details.slice(-4000)}`
            : `AI engine exited with code ${code ?? 'unknown'} without returning JSON output.`
        );
      }

      let parsed: unknown;
      try {
        parsed = JSON.parse(output);
      } catch (error) {
        const details = stderrTail.trim() || safeError(error);
        throw new Error(
          `AI engine returned invalid JSON (exit code ${code ?? 'unknown'}). ${details.slice(-4000)}`
        );
      }
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        throw new Error('AI engine returned an invalid JSON response object.');
      }
      const result = parsed as Record<string, unknown>;
      if (code !== 0 || result.success !== true || !fs.existsSync(job.outputPath)) {
        throw new Error(
          typeof result.error === 'string'
            ? result.error
            : stderrTail.slice(-4000) ||
              `Movie rendering failed (AI engine exit code ${code ?? 'unknown'}).`
        );
      }
      job.status = 'completed';
      job.stage = 'Complete';
      job.progress = 100;
      job.completedAt = Date.now();
      job.result = result;
    } catch (error) {
      job.status = 'failed';
      job.stage = 'Failed';
      job.error = safeError(error).slice(0, 2000);
      void fs.promises.unlink(job.outputPath).catch(() => undefined);
      console.error('[MOVIE MAKER] Processing failed:', job.error);
    }
    void persistJob(job).finally(() => void pumpQueue());
  });
}

async function pumpQueue(): Promise<void> {
  if (pumpingQueue) return;
  pumpingQueue = true;
  try {
    while (children.size < MAX_ACTIVE_JOBS) {
      const queued: MovieJob[] = [];
      for (const name of await fs.promises.readdir(JOB_DIR).catch(() => [])) {
        if (!name.endsWith('.json')) continue;
        try {
          const job = await readJob(name.slice(0, -5));
          if (job?.status === 'queued') queued.push(job);
        } catch (error) {
          console.warn('[MOVIE MAKER] Unable to inspect queued job:', safeError(error));
        }
      }
      queued.sort((a, b) => a.createdAt - b.createdAt);
      const next = queued[0];
      if (!next) return;
      try {
        await startJob(next);
      } catch (error) {
        next.status = 'failed';
        next.stage = 'Failed';
        next.error = `Unable to queue processing: ${safeError(error)}`;
        try {
          await persistJob(next);
        } catch (persistError) {
          console.error('[MOVIE MAKER] Unable to persist queue failure:', safeError(persistError));
        }
      }
    }
  } finally {
    pumpingQueue = false;
  }
}

async function validateVideo(filePath: string): Promise<void> {
  const { stdout } = await execFileAsync(FFPROBE, [
    '-v', 'error',
    '-select_streams', 'v:0',
    '-show_entries', 'stream=codec_type',
    '-of', 'json',
    filePath
  ], { timeout: 60_000, maxBuffer: 1024 * 1024 });
  const result = JSON.parse(stdout) as { streams?: Array<{ codec_type?: string }> };
  if (!result.streams?.some(stream => stream.codec_type === 'video')) {
    throw new Error('The uploaded file does not contain a valid video stream.');
  }
}

router.post('/upload/init', async (req: Request, res: Response) => {
  const file = safeOriginalName(req.body?.fileName);
  const size = Number(req.body?.size);
  const mimeType = typeof req.body?.mimeType === 'string' ? req.body.mimeType : '';
  if (!file) {
    return res.status(400).json({ success: false, message: 'Choose an MP4, MOV, MKV, WebM, or AVI file.' });
  }
  if (!Number.isSafeInteger(size) || size <= 0 || size > MAX_FILE_SIZE) {
    return res.status(413).json({ success: false, message: 'Video size must be between 1 byte and 6 GB.' });
  }
  const id = randomUUID();
  const record: UploadRecord = {
    id,
    originalName: file.name,
    extension: file.extension,
    size,
    mimeType: mimeType.slice(0, 100),
    chunkSize: CHUNK_SIZE,
    status: 'uploading',
    createdAt: Date.now(),
    updatedAt: Date.now(),
    chunks: {}
  };
  try {
    const handle = await fs.promises.open(dataPath(id), 'wx', 0o600);
    try {
      await handle.truncate(size);
    } finally {
      await handle.close();
    }
    await writeJsonAtomic(metadataPath(id), record);
    return res.status(201).json({
      success: true,
      uploadId: id,
      chunkSize: CHUNK_SIZE,
      totalChunks: Math.ceil(size / CHUNK_SIZE),
      expiresInHours: 24
    });
  } catch (error) {
    await Promise.all([
      fs.promises.unlink(dataPath(id)).catch(() => undefined),
      fs.promises.unlink(metadataPath(id)).catch(() => undefined)
    ]);
    console.error('[MOVIE MAKER] Upload initialization failed:', safeError(error));
    return res.status(500).json({ success: false, message: 'Unable to initialize this upload.' });
  }
});

router.post(
  '/upload/chunk',
  expressRawChunk(),
  async (req: Request, res: Response) => {
    const uploadId = req.header('x-upload-id');
    const indexHeader = req.header('x-chunk-index');
    const index = indexHeader && /^\d+$/.test(indexHeader) ? Number(indexHeader) : Number.NaN;
    const body = Buffer.isBuffer(req.body) ? req.body : Buffer.alloc(0);
    if (!isId(uploadId)) return res.status(400).json({ success: false, message: 'Invalid upload ID.' });

    try {
      const result = await withUploadLock(uploadId, async () => {
        const record = await readUpload(uploadId);
        if (!record || record.status !== 'uploading') return { status: 404, message: 'Upload not found or already completed.' };
        const count = Math.ceil(record.size / record.chunkSize);
        if (!Number.isInteger(index) || index < 0 || index >= count) return { status: 400, message: 'Invalid chunk number.' };
        const expectedSize = Math.min(record.chunkSize, record.size - index * record.chunkSize);
        if (body.length !== expectedSize) return { status: 400, message: 'Chunk size does not match the expected range.' };

        const sha256 = createHash('sha256').update(body).digest('hex');
        const suppliedHash = req.header('x-chunk-sha256')?.toLowerCase();
        if (!suppliedHash || !/^[a-f0-9]{64}$/.test(suppliedHash) || suppliedHash !== sha256) {
          return { status: 422, message: 'Chunk integrity check failed. Retry this chunk.' };
        }

        const prior = record.chunks[String(index)];
        if (prior) {
          if (prior.sha256 !== sha256 || prior.size !== body.length) {
            return { status: 409, message: 'A different chunk is already stored at this position.' };
          }
          return { status: 200, uploadedBytes: Object.values(record.chunks).reduce((sum, chunk) => sum + chunk.size, 0), duplicate: true };
        }

        const handle = await fs.promises.open(dataPath(uploadId), 'r+');
        try {
          await handle.write(body, 0, body.length, index * record.chunkSize);
          await handle.sync();
        } finally {
          await handle.close();
        }
        record.chunks[String(index)] = { size: body.length, sha256 };
        record.updatedAt = Date.now();
        await writeJsonAtomic(metadataPath(uploadId), record);
        return { status: 200, uploadedBytes: Object.values(record.chunks).reduce((sum, chunk) => sum + chunk.size, 0), duplicate: false };
      });
      if ('message' in result) return res.status(result.status).json({ success: false, message: result.message });
      return res.status(result.status).json({ success: true, uploadedBytes: result.uploadedBytes, duplicate: result.duplicate });
    } catch (error) {
      console.error('[MOVIE MAKER] Chunk write failed:', safeError(error));
      return res.status(500).json({ success: false, message: 'Unable to store this chunk. Retry safely.' });
    }
  }
);

router.post('/upload/complete', async (req: Request, res: Response) => {
  const uploadId = req.body?.uploadId;
  if (!isId(uploadId)) return res.status(400).json({ success: false, message: 'Invalid upload ID.' });
  try {
    const result = await withUploadLock(uploadId, async () => {
      const record = await readUpload(uploadId);
      if (!record) return { status: 404 as const, message: 'Upload not found.' };
      if (record.status === 'completed') return { status: 200 as const, record };
      const totalChunks = Math.ceil(record.size / record.chunkSize);
      const missing = Array.from({ length: totalChunks }, (_, index) => index)
        .filter(index => !record.chunks[String(index)]);
      if (missing.length) {
        return { status: 409 as const, message: 'Upload is incomplete.', missingChunks: missing.slice(0, 100) };
      }
      const fileStat = await fs.promises.stat(dataPath(uploadId));
      if (fileStat.size !== record.size) return { status: 422 as const, message: 'Uploaded file size does not match the initialized upload.' };
      await validateVideo(dataPath(uploadId));
      record.status = 'completed';
      record.updatedAt = Date.now();
      await writeJsonAtomic(metadataPath(uploadId), record);
      return { status: 200 as const, record };
    });
    if (!('record' in result)) {
      return res.status(result.status).json({
        success: false,
        message: result.message,
        ...('missingChunks' in result ? { missingChunks: result.missingChunks } : {})
      });
    }
    return res.status(result.status).json({
      success: true,
      uploadId,
      originalName: result.record.originalName,
      size: result.record.size,
      status: result.record.status
    });
  } catch (error) {
    console.warn('[MOVIE MAKER] Upload validation failed:', safeError(error));
    return res.status(422).json({ success: false, message: 'The completed upload is not a valid video file.' });
  }
});

router.get('/upload/:uploadId/status', async (req: Request, res: Response) => {
  const uploadId = req.params.uploadId;
  if (!isId(uploadId)) return res.status(400).json({ success: false, message: 'Invalid upload ID.' });
  try {
    const record = await readUpload(uploadId);
    if (!record) return res.status(404).json({ success: false, message: 'Upload not found or expired.' });
    return res.json({
      success: true,
      uploadId,
      status: record.status,
      fileName: record.originalName,
      size: record.size,
      chunkSize: record.chunkSize,
      totalChunks: Math.ceil(record.size / record.chunkSize),
      receivedChunks: Object.keys(record.chunks).map(Number).sort((a, b) => a - b),
      uploadedBytes: Object.values(record.chunks).reduce((sum, chunk) => sum + chunk.size, 0),
      expiresAt: record.createdAt + UPLOAD_TTL_MS
    });
  } catch (error) {
    console.error('[MOVIE MAKER] Upload status failed:', safeError(error));
    return res.status(500).json({ success: false, message: 'Unable to read upload status.' });
  }
});

router.post('/process', async (req: Request, res: Response) => {
  await startupRecovery;
  const uploadId = req.body?.uploadId;
  const durationMinutes = Number(req.body?.durationMinutes);
  const qualityValue: unknown = req.body?.quality;
  const audioModeValue: unknown = req.body?.audioMode;
  const analysisModeValue: unknown = req.body?.analysisMode ?? 'fast_visual';
  const editingStyleValue: unknown = req.body?.editingStyle ?? 'clean';
  if (!isId(uploadId)) return res.status(400).json({ success: false, message: 'Invalid upload ID.' });
  if (durationMinutes !== 10 && durationMinutes !== 15) {
    return res.status(400).json({ success: false, message: 'Choose a 10- or 15-minute output.' });
  }
  if (qualityValue !== 'standard' && qualityValue !== 'high') {
    return res.status(400).json({ success: false, message: 'Choose a valid processing quality.' });
  }
  if (
    audioModeValue !== 'original' &&
    audioModeValue !== 'muted' &&
    audioModeValue !== 'licensed-music'
  ) {
    return res.status(400).json({ success: false, message: 'Choose original audio, muted audio, or licensed music.' });
  }
  if (analysisModeValue !== 'fast_visual' && analysisModeValue !== 'transcript_aware') {
    return res.status(400).json({ success: false, message: 'Choose a supported analysis mode.' });
  }
  if (editingStyleValue !== 'clean' && editingStyleValue !== 'cinematic' && editingStyleValue !== 'social') {
    return res.status(400).json({ success: false, message: 'Choose a supported editing style.' });
  }
  const quality = qualityValue;
  const audioMode = audioModeValue;
  const analysisMode: AnalysisMode = analysisModeValue;
  const editingStyle: EditingStyle = editingStyleValue;
  if (req.body?.copyrightSafe !== undefined && typeof req.body.copyrightSafe !== 'boolean') {
    return res.status(400).json({ success: false, message: 'Copyright-safe mode must be a boolean.' });
  }
  const copyrightSafe = req.body?.copyrightSafe === true;
  if (copyrightSafe && audioMode === 'original') {
    return res.status(400).json({ success: false, message: 'Copyright-safe mode requires muted audio or licensed music.' });
  }
  try {
    const upload = await readUpload(uploadId);
    if (!upload || upload.status !== 'completed') {
      return res.status(404).json({ success: false, message: 'Complete the upload before processing.' });
    }
    const jobId = randomUUID();
    const job: MovieJob = {
      id: jobId,
      uploadId,
      inputPath: dataPath(uploadId),
      outputPath: path.join(OUTPUT_DIR, `${jobId}.mp4`),
      durationMinutes: durationMinutes as 10 | 15,
      quality,
      audioMode,
      analysisMode,
      editingStyle,
      copyrightSafe,
      status: 'queued',
      stage: 'Queued',
      progress: 0,
      createdAt: Date.now(),
      updatedAt: Date.now()
    };
    await persistJob(job);
    void pumpQueue();
    return res.status(202).json({ success: true, jobId, status: job.status });
  } catch (error) {
    console.error('[MOVIE MAKER] Unable to queue job:', safeError(error));
    return res.status(500).json({ success: false, message: 'Unable to start movie processing.' });
  }
});

router.get('/process/:jobId/status', async (req: Request, res: Response) => {
  const jobId = req.params.jobId;
  if (!isId(jobId)) return res.status(400).json({ success: false, message: 'Invalid job ID.' });
  try {
    const job = await readJob(jobId);
    if (!job) return res.status(404).json({ success: false, message: 'Processing job not found or expired.' });
    if (job.status === 'completed' && completedOutputExpiresAt(job) <= Date.now()) {
      await removeExpiredMovieJob(job);
      return res.status(404).json({ success: false, message: 'Movie output expired after 20 minutes.' });
    }
    return res.json({
      success: true,
      jobId,
      status: job.status,
      stage: job.stage,
      progress: job.progress,
      error: job.error,
      copyrightSafe: job.copyrightSafe,
      durationMinutes: job.durationMinutes,
      analysisMode: job.analysisMode || 'fast_visual',
      editingStyle: job.editingStyle || 'clean',
      expiresAt: job.status === 'completed' ? completedOutputExpiresAt(job) : null,
      expiresInMinutes: job.status === 'completed'
        ? Math.max(0, Math.ceil((completedOutputExpiresAt(job) - Date.now()) / 60_000))
        : null,
      downloadUrl: job.status === 'completed' ? `/api/movie-maker/download/${jobId}` : null,
      result: job.status === 'completed' ? job.result : undefined,
      createdAt: job.createdAt,
      updatedAt: job.updatedAt
    });
  } catch (error) {
    console.error('[MOVIE MAKER] Job status failed:', safeError(error));
    return res.status(500).json({ success: false, message: 'Unable to read processing status.' });
  }
});

router.get('/download/:jobId', async (req: Request, res: Response) => {
  const jobId = req.params.jobId;
  if (!isId(jobId)) return res.status(400).json({ success: false, message: 'Invalid job ID.' });
  try {
    const job = await readJob(jobId);
    if (job?.status === 'completed' && completedOutputExpiresAt(job) <= Date.now()) {
      await removeExpiredMovieJob(job);
      return res.status(404).json({ success: false, message: 'Movie output expired after 20 minutes.' });
    }
    if (!job || job.status !== 'completed' || !fs.existsSync(job.outputPath)) {
      return res.status(404).json({ success: false, message: 'The finished movie is not available.' });
    }
    res.setHeader('Cache-Control', 'private, no-store');
    res.setHeader('Content-Type', 'video/mp4');
    if (req.query.download === '1') {
      return res.download(job.outputPath, `clipforge-movie-${job.durationMinutes}min.mp4`);
    }
    return res.sendFile(job.outputPath);
  } catch (error) {
    console.error('[MOVIE MAKER] Download failed:', safeError(error));
    return res.status(500).json({ success: false, message: 'Unable to download the finished movie.' });
  }
});

function expressRawChunk() {
  const express = require('express') as typeof import('express');
  return express.raw({ type: 'application/octet-stream', limit: CHUNK_SIZE });
}

async function recoverAndClean(startup = false): Promise<void> {
  const now = Date.now();
  const protectedUploadIds = new Set<string>();
  for (const name of await fs.promises.readdir(JOB_DIR).catch(() => [])) {
    if (name.endsWith('.tmp')) {
      const filePath = path.join(JOB_DIR, name);
      const stats = await fs.promises.stat(filePath).catch(() => null);
      if (stats && now - stats.mtimeMs > JOB_TTL_MS) {
        await fs.promises.unlink(filePath).catch(() => undefined);
      }
      continue;
    }
    if (!name.endsWith('.json')) continue;
    try {
      const filePath = path.join(JOB_DIR, name);
      const job = JSON.parse(await fs.promises.readFile(filePath, 'utf8')) as MovieJob;
      if (
        !isId(job.id) ||
        !isId(job.uploadId) ||
        job.outputPath !== path.join(OUTPUT_DIR, `${job.id}.mp4`) ||
        job.inputPath !== dataPath(job.uploadId)
      ) continue;
      if (job.status === 'completed' && completedOutputExpiresAt(job) <= now) {
        await removeExpiredMovieJob(job);
      } else if (now - job.createdAt > JOB_TTL_MS) {
        await Promise.all([
          fs.promises.unlink(filePath).catch(() => undefined),
          fs.promises.unlink(path.join(OUTPUT_DIR, `${job.id}.mp4`)).catch(() => undefined),
          fs.promises.rm(path.join(OUTPUT_DIR, `.${job.id}-work`), { recursive: true, force: true }),
          fs.promises.unlink(path.join(UPLOAD_DIR, `.${job.uploadId}.analysis.json`)).catch(() => undefined),
          fs.promises.unlink(path.join(UPLOAD_DIR, `.${job.uploadId}.analysis.npz`)).catch(() => undefined)
        ]);
      } else {
        protectedUploadIds.add(job.uploadId);
        if (startup && (job.status === 'processing' || job.status === 'queued') && !children.has(job.id)) {
          job.status = 'failed';
          job.stage = 'Interrupted';
          job.error = 'The server restarted during processing. Start a new job to resume from the uploaded source.';
          await persistJob(job);
        }
      }
    } catch (error) {
      console.warn('[MOVIE MAKER] Unable to recover a saved job:', safeError(error));
    }
  }
  for (const name of await fs.promises.readdir(UPLOAD_DIR).catch(() => [])) {
    if (name.endsWith('.tmp')) {
      const filePath = path.join(UPLOAD_DIR, name);
      const stats = await fs.promises.stat(filePath).catch(() => null);
      if (stats && now - stats.mtimeMs > UPLOAD_TTL_MS) {
        await fs.promises.unlink(filePath).catch(() => undefined);
      }
      continue;
    }
    if (name.endsWith('.part')) {
      const id = name.slice(0, -5);
      try {
        const [record, stats] = await Promise.all([
          readUpload(id),
          fs.promises.stat(path.join(UPLOAD_DIR, name))
        ]);
        if (!record && now - stats.mtimeMs > UPLOAD_TTL_MS) {
          await Promise.all([
            fs.promises.unlink(path.join(UPLOAD_DIR, name)).catch(() => undefined),
            fs.promises.unlink(path.join(UPLOAD_DIR, `.${id}.analysis.json`)).catch(() => undefined),
            fs.promises.unlink(path.join(UPLOAD_DIR, `.${id}.analysis.npz`)).catch(() => undefined)
          ]);
        }
      } catch (error) {
        console.warn('[MOVIE MAKER] Unable to inspect orphaned upload data:', safeError(error));
      }
      continue;
    }
    if (!name.endsWith('.json')) continue;
    const id = name.slice(0, -5);
    try {
      const record = await readUpload(id);
      if (record && now - record.createdAt > UPLOAD_TTL_MS && !protectedUploadIds.has(id)) {
        await Promise.all([
          fs.promises.unlink(metadataPath(id)).catch(() => undefined),
          fs.promises.unlink(dataPath(id)).catch(() => undefined),
          fs.promises.unlink(path.join(UPLOAD_DIR, `.${id}.analysis.json`)).catch(() => undefined),
          fs.promises.unlink(path.join(UPLOAD_DIR, `.${id}.analysis.npz`)).catch(() => undefined)
        ]);
      }
    } catch (error) {
      console.warn('[MOVIE MAKER] Unable to clean an expired upload:', safeError(error));
    }
  }
}

startupRecovery = recoverAndClean(true).catch(error => {
  console.error('[MOVIE MAKER] Startup recovery failed:', safeError(error));
});
const cleanupTimer = setInterval(() => void recoverAndClean(false), 30_000);
cleanupTimer.unref();

export default router;
