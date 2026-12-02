import { ChangeDetectorRef, Component } from '@angular/core';
import { RouterLink } from '@angular/router';
import { HttpClient } from '@angular/common/http';
import { CommonModule } from '@angular/common';
import { finalize } from 'rxjs';
import { environment } from '../../../environments/environment';
import { VideoService } from '../../services/video';

interface GeneratedClip {
  filename: string;
  duration: number;
  start: number;
  end: number;
  score?: number;
  interestScore?: number;
  path?: string;
  url?: string;
  previewUrl?: string;
  videoUrl?: string;
  absoluteUrl?: string;
  downloadUrl?: string;
  absoluteDownloadUrl?: string;
  mood?: string;
  music?: unknown;
  filter?: string;
  backgroundStyle?: string;
  backgroundColors?: string[];
  effects?: string[];
  captionCount?: number;
  backgroundBlur?: unknown;
}

interface ProcessingResult {
  success: boolean;
  message: string;
  totalClips: number;
  highlightCount?: number;
  duration: number;
  language: string;
  clips: GeneratedClip[];
  highlights?: GeneratedClip[];
  jobId: string;
  downloadUrl: string;
  downloadUrlAbsolute?: string;
  expiresInMinutes: number;
  timeline?: unknown[];
  analysis?: unknown;
}

@Component({
  selector: 'app-home',
  standalone: true,
  imports: [RouterLink, CommonModule],
  templateUrl: './home.html',
  styleUrl: './home.scss'
})
export class Home {
  private readonly API_URL = `${environment.apiUrl}/videos`;

  isProcessing = false;
  isDownloading = false;
  downloadStatus = '';
  result: ProcessingResult | null = null;
  processingError = '';

  constructor(
    private http: HttpClient,
    private videoService: VideoService,
    private changeDetector: ChangeDetectorRef
  ) {}

  processVideoUrl(url: string): void {
    const videoUrl = url.trim();

    if (!videoUrl) {
      alert('Please paste a YouTube or Facebook video URL.');
      return;
    }

    let parsedUrl: URL;

    try {
      parsedUrl = new URL(videoUrl);
    } catch {
      alert('Please enter a valid video URL.');
      return;
    }

    const hostname = parsedUrl.hostname.toLowerCase();

    const isYouTube =
      hostname === 'youtube.com' ||
      hostname.endsWith('.youtube.com') ||
      hostname === 'youtu.be';

    const isFacebook =
      hostname === 'facebook.com' ||
      hostname.endsWith('.facebook.com') ||
      hostname === 'fb.watch';

    if (!isYouTube && !isFacebook) {
      alert('Only YouTube and Facebook URLs are supported.');
      return;
    }

    if (this.isProcessing) return;

    this.isProcessing = true;
    this.result = null;
    this.processingError = '';

    this.http.post<ProcessingResult>(
      `${this.API_URL}/process-url`,
      { url: videoUrl }
    ).pipe(
      finalize(() => {
        this.isProcessing = false;
        this.changeDetector.detectChanges();
      })
    ).subscribe({
      next: (response) => {
        const payload = (response as ProcessingResult & {
          body?: ProcessingResult;
        })?.body ?? response;
        const clips = Array.isArray(payload?.clips) && payload.clips.length
          ? payload.clips
          : Array.isArray(payload?.highlights)
            ? payload.highlights
            : [];

        if (!payload?.success || !payload.jobId || clips.length === 0) {
          this.processingError =
            payload?.message || 'No highlight clips were generated.';
          alert(this.processingError);
          this.changeDetector.detectChanges();
          return;
        }

        this.result = {
          ...payload,
          clips,
          highlights: clips,
          totalClips:
            payload.totalClips ??
            payload.highlightCount ??
            clips.length
        };
        this.changeDetector.detectChanges();
      },

      error: (error) => {
        console.error('Video URL processing error:', error);
        this.processingError =
          error?.error?.error ||
          error?.error?.message ||
          'Unable to process this video.';

        alert(this.processingError);
        this.changeDetector.detectChanges();
      }
    });
  }

  resolveClipUrl(clip: GeneratedClip): string {
    const url =
      clip.previewUrl ||
      clip.url ||
      clip.path ||
      clip.videoUrl ||
      clip.absoluteUrl ||
      '';

    if (!url) return '';

    if (/^https?:\/\//i.test(url)) {
      return url;
    }

    return `${environment.apiUrl.replace(/\/api$/, '')}/${url.replace(/^\/+/, '')}`;
  }

  resolveClipDownloadUrl(clip: GeneratedClip): string {
    const url = clip.absoluteDownloadUrl || clip.downloadUrl || '';

    if (!url) return '';

    if (/^https?:\/\//i.test(url)) {
      return url;
    }

    return `${environment.apiUrl.replace(/\/api$/, '')}/${url.replace(/^\/+/, '')}`;
  }

  async downloadAllClips(): Promise<void> {
    if (!this.result?.jobId || this.isDownloading) return;

    this.isDownloading = true;
    this.downloadStatus = 'Preparing streamed ZIP download...';

    const downloadUrl = this.videoService.getAllDownloadUrl(this.result.jobId);
    this.changeDetector.detectChanges();

    try {
      const result = await this.videoService.saveStreamToFile(
        downloadUrl,
        'ClipForge-AI-Clips.zip',
        (progress, bytes) => {
          this.downloadStatus = progress === null
            ? `Downloaded ${(bytes / 1024 / 1024).toFixed(1)} MB...`
            : `Downloading ZIP... ${progress.toFixed(0)}%`;
          this.changeDetector.detectChanges();
        }
      );
      this.downloadStatus = result === 'saved'
        ? 'ZIP saved successfully.'
        : 'Your browser is streaming the ZIP. Check its downloads list for progress.';
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        this.downloadStatus = 'Download cancelled.';
      } else {
        console.error('Download error:', error);
        this.downloadStatus = '';
        alert(error instanceof Error
          ? error.message
          : 'Download failed or expired. Please generate your clips again.');
      }
    } finally {
      this.isDownloading = false;
      this.changeDetector.detectChanges();
    }
  }
}