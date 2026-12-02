import { Component, DestroyRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpEventType } from '@angular/common/http';
import { RouterLink } from '@angular/router';
import { interval, startWith, Subscription, switchMap } from 'rxjs';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { movieMakerErrorMessage, VideoService } from '../../services/video';

interface UploadSession {
  uploadId: string;
  name: string;
  size: number;
  lastModified: number;
}

@Component({
  selector: 'app-movie-maker',
  standalone: true,
  imports: [CommonModule, RouterLink],
  templateUrl: './movie-maker.html',
  styleUrl: './movie-maker.scss'
})
export class MovieMaker {
  readonly MAX_FILE_SIZE = 6 * 1024 * 1024 * 1024;
  readonly SESSION_KEY = 'clipforge-movie-maker-upload-v1';
  readonly JOB_KEY = 'clipforge-movie-maker-job-v1';

  selectedFile: File | null = null;
  isDragging = false;
  uploading = false;
  paused = false;
  processing = false;
  uploadProgress = 0;
  uploadedBytes = 0;
  currentChunkBytes = 0;
  uploadSpeed = 0;
  durationMinutes: 10 | 15 = 10;
  quality: 'standard' | 'high' = 'standard';
  audioMode: 'original' | 'muted' | 'licensed-music' = 'original';
  editingStyle: 'clean' | 'cinematic' | 'social' = 'clean';
  copyrightSafe = false;
  currentStage = '';
  processingProgress = 0;
  uploadId = '';
  jobId = '';
  previewUrl = '';
  errorMessage = '';
  successMessage = '';

  private chunkSize = 8 * 1024 * 1024;
  private receivedChunks = new Set<number>();
  private uploadStartedAt = 0;
  private destroyed = false;
  private jobPolling?: Subscription;

  constructor(
    private readonly videoService: VideoService,
    private readonly destroyRef: DestroyRef
  ) {
    this.destroyRef.onDestroy(() => {
      this.destroyed = true;
      this.jobPolling?.unsubscribe();
    });
    const savedJob = localStorage.getItem(this.JOB_KEY);
    if (savedJob && /^[0-9a-f-]{36}$/i.test(savedJob)) {
      this.jobId = savedJob;
      window.setTimeout(() => this.pollJob(), 0);
    }
  }

  onDragOver(event: DragEvent): void {
    event.preventDefault();
    this.isDragging = true;
  }

  onDragLeave(event: DragEvent): void {
    event.preventDefault();
    this.isDragging = false;
  }

  onDrop(event: DragEvent): void {
    event.preventDefault();
    this.isDragging = false;
    const file = event.dataTransfer?.files.item(0);
    if (file) void this.selectFile(file);
  }

  onFileSelected(event: Event): void {
    const input = event.currentTarget as HTMLInputElement;
    const file = input.files?.item(0);
    if (file) void this.selectFile(file);
    input.value = '';
  }

  private async selectFile(file: File): Promise<void> {
    if (this.uploading || this.processing) return;
    this.errorMessage = '';
    this.successMessage = '';
    this.previewUrl = '';
    this.jobId = '';
    this.jobPolling?.unsubscribe();
    localStorage.removeItem(this.JOB_KEY);
    this.uploadId = '';
    this.receivedChunks.clear();

    const extension = file.name.split('.').pop()?.toLowerCase();
    if (!extension || !['mp4', 'mov', 'mkv', 'webm', 'avi'].includes(extension)) {
      this.selectedFile = null;
      this.errorMessage = 'Choose an MP4, MOV, MKV, WebM, or AVI video.';
      return;
    }
    if (file.size <= 0 || file.size > this.MAX_FILE_SIZE) {
      this.selectedFile = null;
      this.errorMessage = 'Video size must be greater than 0 and no more than 6 GB.';
      return;
    }

    this.selectedFile = file;
    this.uploadProgress = 0;
    this.uploadedBytes = 0;
    this.uploadSpeed = 0;
    const session = this.readSession();
    if (
      session &&
      session.name === file.name &&
      session.size === file.size &&
      session.lastModified === file.lastModified
    ) {
      this.uploadId = session.uploadId;
      try {
        const status = await this.videoService.getMovieUploadStatus(this.uploadId).toPromise();
        if (status?.success && status.status === 'uploading') {
          this.receivedChunks = new Set<number>(status.receivedChunks || []);
          this.uploadedBytes = Number(status.uploadedBytes) || 0;
          this.uploadProgress = Math.min(100, this.uploadedBytes / file.size * 100);
          this.successMessage = 'Resumable upload found. Continue when ready.';
          return;
        }
        if (status?.success && status.status === 'completed') {
          this.uploadedBytes = file.size;
          this.uploadProgress = 100;
          this.successMessage = 'Upload already complete. Start movie creation when ready.';
          return;
        }
      } catch {
        this.clearSession();
        this.uploadId = '';
      }
    }
    this.successMessage = '';
  }

  toggleCopyrightSafe(event: Event): void {
    this.copyrightSafe = (event.currentTarget as HTMLInputElement).checked;
    if (this.copyrightSafe && this.audioMode === 'original') {
      this.audioMode = 'licensed-music';
    } else if (!this.copyrightSafe && this.audioMode === 'licensed-music') {
      this.audioMode = 'original';
    }
  }

  setDuration(event: Event): void {
    this.durationMinutes = (event.currentTarget as HTMLSelectElement).value === '15' ? 15 : 10;
  }

  setQuality(event: Event): void {
    this.quality = (event.currentTarget as HTMLSelectElement).value === 'high' ? 'high' : 'standard';
  }

  setAudioMode(event: Event): void {
    const mode = (event.currentTarget as HTMLSelectElement).value;
    if (mode === 'muted' || mode === 'licensed-music') this.audioMode = mode;
    else if (!this.copyrightSafe) this.audioMode = 'original';
  }

  setEditingStyle(event: Event): void {
    const style = (event.currentTarget as HTMLSelectElement).value;
    this.editingStyle =
      style === 'cinematic' || style === 'social' ? style : 'clean';
  }

  async uploadAndCreate(): Promise<void> {
    if (!this.selectedFile || this.uploading || this.processing) return;
    this.errorMessage = '';
    this.successMessage = '';
    this.uploading = true;
    this.paused = false;
    this.uploadStartedAt = Date.now();

    try {
      if (!this.uploadId) {
        const initialized = await this.videoService.initMovieUpload(this.selectedFile).toPromise();
        if (!initialized?.success || !initialized.uploadId) {
          throw new Error(initialized?.message || 'Unable to initialize the upload.');
        }
        this.uploadId = initialized.uploadId;
        this.chunkSize = Number(initialized.chunkSize) || this.chunkSize;
        this.persistSession();
      }

      const status = await this.videoService.getMovieUploadStatus(this.uploadId).toPromise();
      if (!status?.success) throw new Error('Unable to resume this upload.');
      this.receivedChunks = new Set<number>(status.receivedChunks || []);
      this.uploadedBytes = Number(status.uploadedBytes) || 0;
      const totalChunks = Math.ceil(this.selectedFile.size / this.chunkSize);

      for (let index = 0; index < totalChunks; index++) {
        while (this.paused && !this.destroyed) {
          await this.delay(250);
        }
        if (this.destroyed) return;
        if (this.receivedChunks.has(index)) continue;

        const start = index * this.chunkSize;
        const chunk = this.selectedFile.slice(start, Math.min(start + this.chunkSize, this.selectedFile.size));
        const digest = await crypto.subtle.digest('SHA-256', await chunk.arrayBuffer());
        const sha256 = Array.from(new Uint8Array(digest))
          .map(value => value.toString(16).padStart(2, '0'))
          .join('');

        let uploaded = false;
        let lastError: unknown;
        for (let attempt = 0; attempt < 3 && !uploaded; attempt++) {
          this.currentChunkBytes = 0;
          try {
            await this.sendChunk(index, chunk, sha256);
            uploaded = true;
          } catch (error) {
            lastError = error;
            if (attempt < 2) await this.delay(500 * (attempt + 1));
          }
        }
        if (!uploaded) throw lastError instanceof Error ? lastError : new Error('Chunk upload failed. Resume to retry.');
        this.receivedChunks.add(index);
        this.uploadedBytes += chunk.size;
        this.currentChunkBytes = 0;
        this.uploadProgress = Math.min(100, this.uploadedBytes / this.selectedFile.size * 100);
      }

      const completed = await this.videoService.completeMovieUpload(this.uploadId).toPromise();
      if (!completed?.success) throw new Error(completed?.message || 'Upload integrity validation failed.');
      this.uploadedBytes = this.selectedFile.size;
      this.uploadProgress = 100;
      this.uploading = false;
      this.successMessage = 'Upload verified. Starting AI movie creation...';
      await this.startProcessing();
    } catch (error) {
      this.uploading = false;
      this.paused = false;
      this.currentChunkBytes = 0;
      this.errorMessage = movieMakerErrorMessage(error, 'Upload failed. Resume to continue safely.');
    }
  }

  pauseUpload(): void {
    this.paused = true;
  }

  resumeUpload(): void {
    if (this.uploading) {
      this.paused = false;
      return;
    }
    void this.uploadAndCreate();
  }

  private sendChunk(index: number, chunk: Blob, sha256: string): Promise<void> {
    return new Promise((resolve, reject) => {
      this.videoService.uploadMovieChunk(this.uploadId, index, chunk, sha256).subscribe({
        next: event => {
          if (event.type === HttpEventType.UploadProgress) {
            this.currentChunkBytes = event.loaded;
            this.uploadProgress = Math.min(
              100,
              (this.uploadedBytes + this.currentChunkBytes) / (this.selectedFile?.size || 1) * 100
            );
            const seconds = Math.max(0.5, (Date.now() - this.uploadStartedAt) / 1000);
            this.uploadSpeed = (this.uploadedBytes + this.currentChunkBytes) / seconds;
          }
          if (event.type === HttpEventType.Response) resolve();
        },
        error: reject
      });
    });
  }

  private async startProcessing(): Promise<void> {
    if (!this.uploadId) return;
    try {
      const response = await this.videoService.startMovieJob({
        uploadId: this.uploadId,
        durationMinutes: this.durationMinutes,
        quality: this.quality,
        audioMode: this.audioMode,
        copyrightSafe: this.copyrightSafe,
        analysisMode: 'fast_visual',
        editingStyle: this.editingStyle
      }).toPromise();
      if (!response?.success || !response.jobId) {
        throw new Error(response?.message || 'Unable to start AI movie creation.');
      }
      this.jobId = response.jobId;
      localStorage.setItem(this.JOB_KEY, this.jobId);
      this.processing = true;
      this.currentStage = 'Queued';
      this.processingProgress = 0;
      this.successMessage = '';
      this.pollJob();
    } catch (error) {
      this.errorMessage = movieMakerErrorMessage(error, 'Unable to start AI movie creation.');
    }
  }

  private pollJob(): void {
    if (!this.jobId) return;
    this.jobPolling?.unsubscribe();
    this.jobPolling = interval(2500).pipe(
      startWith(0),
      switchMap(() => this.videoService.getMovieJobStatus(this.jobId)),
      takeUntilDestroyed(this.destroyRef)
    ).subscribe({
      next: status => {
        if (!status?.success) return;
        if (status.durationMinutes === 10 || status.durationMinutes === 15) {
          this.durationMinutes = status.durationMinutes;
        }
        this.currentStage = status.stage || 'Processing';
        this.processingProgress = Number(status.progress) || 0;
        if (status.status === 'processing' || status.status === 'queued') {
          this.processing = true;
        }
        if (status.status === 'completed') {
          this.processing = false;
          this.previewUrl = this.videoService.getMovieDownloadUrl(this.jobId);
          const warnings: unknown = status.result?.analysis?.warnings;
          const warning = Array.isArray(warnings)
            ? warnings.find((item): item is string => typeof item === 'string')
            : undefined;
          this.successMessage = warning
            ? `Your AI movie summary is ready to preview. It expires in 20 minutes. ${warning}`
            : 'Your AI movie summary is ready to preview. It expires in 20 minutes.';
          this.jobPolling?.unsubscribe();
        } else if (status.status === 'failed') {
          this.processing = false;
          this.errorMessage = status.error || 'AI movie processing failed.';
          this.jobPolling?.unsubscribe();
        }
      },
      error: error => {
        this.processing = false;
        this.errorMessage = movieMakerErrorMessage(
          error,
          'Lost connection to the processing job. Refresh the job status to retry.'
        );
        this.jobPolling?.unsubscribe();
      }
    });
  }

  downloadMovie(): void {
    if (this.jobId && !this.processing) {
      window.location.assign(this.videoService.getMovieDownloadUrl(this.jobId, true));
    }
  }

  get displayedUploadedBytes(): number {
    return Math.min(this.selectedFile?.size || 0, this.uploadedBytes + this.currentChunkBytes);
  }

  formatFileSize(bytes: number): string {
    if (bytes <= 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB'];
    const index = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
    return `${(bytes / Math.pow(1024, index)).toFixed(index ? 2 : 0)} ${units[index]}`;
  }

  formatSpeed(bytesPerSecond: number): string {
    return `${this.formatFileSize(bytesPerSecond)}/s`;
  }

  private readSession(): UploadSession | null {
    try {
      const value = localStorage.getItem(this.SESSION_KEY);
      return value ? JSON.parse(value) as UploadSession : null;
    } catch {
      return null;
    }
  }

  private persistSession(): void {
    if (!this.selectedFile || !this.uploadId) return;
    const session: UploadSession = {
      uploadId: this.uploadId,
      name: this.selectedFile.name,
      size: this.selectedFile.size,
      lastModified: this.selectedFile.lastModified
    };
    localStorage.setItem(this.SESSION_KEY, JSON.stringify(session));
  }

  private clearSession(): void {
    localStorage.removeItem(this.SESSION_KEY);
  }

  private delay(milliseconds: number): Promise<void> {
    return new Promise(resolve => window.setTimeout(resolve, milliseconds));
  }
}
