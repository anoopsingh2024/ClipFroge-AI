
import { Component, ChangeDetectorRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpEventType } from '@angular/common/http';

import { MusicTrack, VideoService } from '../../services/video';

interface ProcessedClip {
  filename: string;
  path: string;
  url: string;
  downloadUrl: string;

  duration: number;
  start: number;
  end: number;

  score?: number;
  interestScore: number;
  captionCount: number;
  editingStyle?: string;
  filter?: string;
  outputFormat?: string;

  mood?: string;

  music?: {
    filename: string;
    licenseType: string;
    licenseUrl?: string;
    attribution?: string;
    mood?: string;
  } | null;

  selectedEffects?: string[];
  framing?: string;

  keyframeAnimation?: string;

  keyframes?: Array<{
    time: number;
    zoom: number;
  }>;
}

@Component({
  selector: 'app-upload',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './upload.html',
  styleUrl: './upload.scss'
})
export class Upload {

  selectedFile: File | null = null;
  editingStyle: 'clean' | 'cinematic' | 'social' = 'clean';
  outputFormat: '9:16' | '16:9' | '1:1' = '9:16';
  voiceVolume = 20;
  musicVolume = 8;
  musicTracks: MusicTrack[] = [];
  selectedMusicTrack: string | null = null;
  musicCatalogError = '';

  isDragging = false;

  uploading = false;
  processing = false;
  downloading = false;
  downloadStatus = '';
  downloadProgress: number | null = null;

  uploadProgress = 0;

  errorMessage = '';
  successMessage = '';

  clips: ProcessedClip[] = [];

  timeline: any[] = [];

  totalClips = 0;

  jobId = '';

  expiresInMinutes = 20;

  processedVideoUrl = '';
  processedVideoFilename = '';

  readonly MAX_FILE_SIZE = 1024 * 1024 * 1024;

  constructor(
    private videoService: VideoService,
    private cdr: ChangeDetectorRef
  ) {
    this.videoService.getMusicCatalog().subscribe({
      next: response => {
        this.musicTracks = Array.isArray(response.music) ? response.music : [];
        this.cdr.detectChanges();
      },
      error: () => {
        this.musicCatalogError = 'Music preview is unavailable right now. Automatic music selection remains enabled.';
        this.cdr.detectChanges();
      }
    });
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

    const files = event.dataTransfer?.files;

    if (files && files.length > 0) {
      this.handleFile(files[0]);
    }
  }

  onFileSelected(event: Event): void {
    const input = event.target as HTMLInputElement;

    if (input.files && input.files.length > 0) {
      this.handleFile(input.files[0]);
      input.value = '';
    }
  }

  handleFile(file: File): void {
    if (this.uploading || this.processing) return;

    this.errorMessage = '';
    this.successMessage = '';

    this.clearResults();

    this.uploadProgress = 0;

    const allowedTypes = [
      'video/mp4',
      'video/webm',
      'video/quicktime'
    ];

    if (!allowedTypes.includes(file.type)) {
      this.errorMessage =
        'Only MP4, MOV and WebM videos are allowed.';
      return;
    }

    if (file.size > this.MAX_FILE_SIZE) {
      this.errorMessage =
        'Video size cannot exceed 1 GB.';
      return;
    }

    this.selectedFile = file;

    console.log('Selected Video:', file.name);
    console.log('Video Size:', this.formatFileSize(file.size));

    this.cdr.detectChanges();
  }

  removeFile(): void {
    if (this.uploading || this.processing) return;

    this.selectedFile = null;

    this.uploadProgress = 0;

    this.errorMessage = '';
    this.successMessage = '';

    this.clearResults();

    this.cdr.detectChanges();
  }

  uploadVideo(): void {
    if (
      !this.selectedFile ||
      this.uploading ||
      this.processing
    ) {
      return;
    }

    this.uploading = true;
    this.processing = false;

    this.uploadProgress = 0;

    this.errorMessage = '';
    this.successMessage = '';

    this.clearResults();

    this.cdr.detectChanges();

    const fileToUpload = this.selectedFile;

    console.log('Starting video upload...');

    this.videoService.uploadVideo(fileToUpload).subscribe({

      next: (event: any) => {

        if (event.type === HttpEventType.UploadProgress) {
          const total = event.total || fileToUpload.size;

          if (total > 0) {
            this.uploadProgress = Math.min(
              100,
              Math.round((event.loaded / total) * 100)
            );
          }

          this.cdr.detectChanges();
        }

        if (event.type === HttpEventType.Response) {
          const response = event.body;

          console.log('UPLOAD COMPLETED:', response);

          this.uploading = false;
          this.uploadProgress = 100;

          if (
            !response?.success ||
            !response.video?.filename
          ) {
            this.errorMessage =
              'Invalid video upload response.';

            this.cdr.detectChanges();
            return;
          }

          this.startProcessing(response.video.filename);
        }
      },

      error: (error: any) => {
        console.error('UPLOAD ERROR:', error);

        this.uploading = false;
        this.processing = false;

        this.errorMessage =
          error?.error?.message ||
          'Video upload failed. Please try again.';

        this.cdr.detectChanges();
      }

    });
  }

  startProcessing(filename: string): void {
    if (this.processing) return;

    this.uploading = false;
    this.uploadProgress = 100;

    this.processing = true;

    this.successMessage =
      'Upload complete! Fast visual/audio mode is finding highlight moments and editing your clips...';

    this.errorMessage = '';

    this.cdr.detectChanges();

    console.log('PROCESSING FUNCTION CALLED:', filename);

    this.videoService.processVideo(filename, {
      analysisMode: 'fast_visual',
      editingStyle: this.editingStyle,
      outputFormat: this.outputFormat,
      voiceVolume: this.voiceVolume / 100,
      musicVolume: this.musicVolume / 100,
      musicTrack: this.selectedMusicTrack
    }).subscribe({

      next: (response: any) => {
        console.log('AI PROCESSING RESPONSE:', response);

        this.processing = false;

        if (
          !response?.success ||
          !Array.isArray(response.clips) ||
          response.clips.length === 0
        ) {
          this.errorMessage =
            response?.message ||
            'No interesting clips were generated.';

          this.successMessage = '';

          this.cdr.detectChanges();
          return;
        }

        this.jobId = response.jobId || '';

        this.expiresInMinutes =
          response.expiresInMinutes || 30;

        this.clips = response.clips.map((clip: any) => ({
          ...clip,

          url: this.videoService.getClipUrl(
            clip.url || clip.path
          ),

          path: clip.path || clip.url || '',

          downloadUrl: this.videoService.getClipUrl(
            clip.downloadUrl ||
            clip.url ||
            clip.path
          ),

          interestScore:
            clip.interestScore ?? clip.score ?? 0,

          captionCount:
            clip.captionCount ?? 0,

          selectedEffects:
            clip.selectedEffects ?? []
        }));

        this.timeline = Array.isArray(response.timeline)
          ? response.timeline
          : [];

        this.totalClips = this.clips.length;

        this.processedVideoUrl =
          this.clips[0].url;

        this.processedVideoFilename =
          this.clips[0].filename;

        this.successMessage =
          `${this.totalClips} highlight clip(s) are ready! They expire in ${this.expiresInMinutes} minutes. 🎉`;

        this.cdr.detectChanges();
      },

      error: (error: any) => {
        console.error('AI PROCESSING ERROR:', error);

        this.processing = false;

        this.errorMessage =
          error?.error?.message ||
          error?.error?.error ||
          'Video processing failed. Please try again.';

        this.successMessage = '';

        this.cdr.detectChanges();
      }

    });
  }

  async downloadClip(clip: ProcessedClip): Promise<void> {
    if (!clip?.downloadUrl) return;
    await this.downloadFile(clip.downloadUrl, clip.filename || 'clipforge-highlight.mp4');
  }

  async downloadShort(): Promise<void> {
    const firstClip = this.clips[0];

    if (firstClip) {
      await this.downloadClip(firstClip);
      return;
    }

    if (!this.processedVideoUrl || this.downloading) {
      return;
    }

    await this.downloadFile(
      this.processedVideoUrl,
      this.processedVideoFilename || 'clipforge-short.mp4'
    );
  }

  async downloadAllClips(): Promise<void> {
    if (!this.jobId || this.downloading) return;
    await this.downloadFile(
      this.videoService.getAllDownloadUrl(this.jobId),
      'ClipForge-AI-Clips.zip'
    );
  }

  private async downloadFile(url: string, filename: string): Promise<void> {
    if (this.downloading) return;
    this.downloading = true;
    this.errorMessage = '';
    this.downloadStatus = 'Preparing streamed download...';
    this.downloadProgress = 0;

    this.cdr.detectChanges();

    try {
      const result = await this.videoService.saveStreamToFile(
        url,
        filename,
        (progress, bytes) => {
          this.downloadProgress = progress;
          this.downloadStatus = progress === null
            ? `Downloaded ${this.formatFileSize(bytes)}...`
            : `Downloading... ${progress.toFixed(0)}%`;
          this.cdr.detectChanges();
        }
      );
      if (result === 'saved') {
        this.downloadProgress = 100;
        this.downloadStatus = `${filename} saved successfully.`;
      } else {
        this.downloadProgress = null;
        this.downloadStatus = 'Your browser is streaming the download. Check its downloads list for progress.';
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        this.downloadStatus = 'Download cancelled.';
        this.downloadProgress = null;
      } else {
        console.error('DOWNLOAD ERROR:', error);
        this.errorMessage = error instanceof Error
          ? error.message
          : 'Unable to download this file. Please try again.';
        this.downloadStatus = '';
        this.downloadProgress = null;
      }
    } finally {
      this.downloading = false;
      this.cdr.detectChanges();
    }
  }

  formatFileSize(bytes: number): string {
    if (bytes === 0) return '0 Bytes';

    const units = ['Bytes', 'KB', 'MB', 'GB'];

    const index = Math.min(
      units.length - 1,
      Math.floor(Math.log(bytes) / Math.log(1024))
    );

    return (
      parseFloat(
        (bytes / Math.pow(1024, index)).toFixed(2)
      ) +
      ' ' +
      units[index]
    );
  }

  setEditingStyle(event: Event): void {
    const style = (event.currentTarget as HTMLSelectElement).value;
    this.editingStyle =
      style === 'cinematic' || style === 'social' ? style : 'clean';
  }

  setOutputFormat(event: Event): void {
    const format = (event.currentTarget as HTMLSelectElement).value;
    this.outputFormat = format === '16:9' || format === '1:1' ? format : '9:16';
  }

  setVoiceVolume(event: Event): void {
    this.voiceVolume = this.readVolume(event);
  }

  setMusicVolume(event: Event): void {
    this.musicVolume = this.readVolume(event);
  }

  setMusicTrack(event: Event): void {
    const filename = (event.currentTarget as HTMLSelectElement).value;
    this.selectedMusicTrack = filename || null;
  }

  get selectedTrackPreviewUrl(): string {
    return this.selectedMusicTrack
      ? this.videoService.getMusicPreviewUrl(this.selectedMusicTrack)
      : '';
  }

  private readVolume(event: Event): number {
    const value = Number((event.currentTarget as HTMLInputElement).value);
    return Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  }

  private clearResults(): void {
    this.clips = [];
    this.timeline = [];
    this.totalClips = 0;

    this.jobId = '';

    this.processedVideoUrl = '';
    this.processedVideoFilename = '';
    this.downloadStatus = '';
    this.downloadProgress = null;
  }

  goBack(): void {
    window.history.back();
  }
}