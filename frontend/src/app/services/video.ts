
import { Injectable } from '@angular/core';
import {
  HttpErrorResponse,
  HttpClient,
  HttpEvent,
  HttpHeaders,
  HttpRequest
} from '@angular/common/http';

import { Observable } from 'rxjs';
import { environment } from '../../environments/environment';

export interface MusicTrack {
  filename: string;
  title: string;
  mood: string;
  licenseType: string;
  attribution: string;
}

interface StreamWritable {
  write(data: Uint8Array): Promise<void>;
  close(): Promise<void>;
  abort?(): Promise<void>;
}

interface StreamFileHandle {
  createWritable(): Promise<StreamWritable>;
}

interface FilePickerWindow extends Window {
  showSaveFilePicker?: (options: {
    suggestedName: string;
  }) => Promise<StreamFileHandle>;
}

export function movieMakerErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof HttpErrorResponse) {
    const body: unknown = error.error;
    if (
      typeof body === 'object' &&
      body !== null &&
      !(body instanceof SyntaxError) &&
      'message' in body &&
      typeof body.message === 'string'
    ) {
      return body.message;
    }
    if (typeof body === 'string' && body.trim()) {
      try {
        const parsed: unknown = JSON.parse(body);
        if (
          typeof parsed === 'object' &&
          parsed !== null &&
          'message' in parsed &&
          typeof parsed.message === 'string'
        ) {
          return parsed.message;
        }
      } catch {
        return body;
      }
    }
    return fallback;
  }
  return error instanceof Error ? error.message : fallback;
}

@Injectable({
  providedIn: 'root'
})
export class VideoService {

  readonly API_URL = `${environment.apiUrl}/videos`;
  readonly MOVIE_MAKER_URL = `${environment.apiUrl}/movie-maker`;

  constructor(private http: HttpClient) {}

  uploadVideo(file: File): Observable<HttpEvent<any>> {
    const formData = new FormData();

    formData.append('video', file);

    const request = new HttpRequest(
      'POST',
      `${this.API_URL}/upload`,
      formData,
      {
        reportProgress: true
      }
    );

    return this.http.request(request);
  }

  processVideo(
    filename: string,
    options: {
      analysisMode?: 'fast_visual' | 'transcript_aware';
      editingStyle?: 'clean' | 'cinematic' | 'social';
      outputFormat?: '9:16' | '16:9' | '1:1';
      voiceVolume?: number;
      musicVolume?: number;
      musicTrack?: string | null;
    } = {}
  ): Observable<any> {
    return this.http.post(
      `${this.API_URL}/process/${encodeURIComponent(filename)}`,
      {
        analysisMode: options.analysisMode || 'fast_visual',
        editingStyle: options.editingStyle || 'clean',
        outputFormat: options.outputFormat || '9:16',
        voiceVolume: options.voiceVolume ?? 0.2,
        musicVolume: options.musicVolume ?? 0.08,
        musicTrack: options.musicTrack ?? null
      }
    );
  }

  processVideoUrl(
    url: string,
    options: { analysisMode?: 'fast_visual' | 'transcript_aware'; editingStyle?: 'clean' | 'cinematic' | 'social' } = {}
  ): Observable<any> {
    return this.http.post(
      `${this.API_URL}/process-url`,
      {
        url,
        analysisMode: options.analysisMode || 'fast_visual',
        editingStyle: options.editingStyle || 'clean'
      }
    );
  }

  getClipUrl(url: string): string {
    if (!url) return '';

    if (/^https?:\/\//i.test(url)) {
      return url;
    }

    const cleanPath = url.replace(/^\/+/, '');

    if (cleanPath.startsWith('api/')) {
      return `${environment.apiUrl.replace(/\/api$/, '')}/${cleanPath}`;
    }

    return `${this.API_URL}/${cleanPath}`;
  }

  getDownloadUrl(url: string): string {
    return this.getClipUrl(url);
  }

  getAllDownloadUrl(jobId: string): string {
    return `${this.API_URL}/download/${encodeURIComponent(jobId)}`;
  }

  getMusicPreviewUrl(filename: string): string {
    return `${environment.apiUrl}/editor/music/${encodeURIComponent(filename)}`;
  }

  getMusicCatalog(): Observable<{ success: boolean; music: MusicTrack[] }> {
    return this.http.get<{ success: boolean; music: MusicTrack[] }>(
      `${environment.apiUrl}/editor/catalog`
    );
  }

  async saveStreamToFile(
    url: string,
    filename: string,
    onProgress?: (percentage: number | null, downloadedBytes: number) => void
  ): Promise<'saved' | 'browser'> {
    const picker = (window as FilePickerWindow).showSaveFilePicker;
    if (!picker) {
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      link.rel = 'noopener';
      document.body.appendChild(link);
      link.click();
      link.remove();
      return 'browser';
    }

    const fileHandle = await picker.call(window, { suggestedName: filename });
    const response = await fetch(url);
    if (!response.ok) {
      let message = `Download failed (${response.status}).`;
      try {
        const body: unknown = await response.json();
        if (
          typeof body === 'object' &&
          body !== null &&
          'message' in body &&
          typeof body.message === 'string'
        ) {
          message = body.message;
        }
      } catch {
        // Keep the HTTP status message when the server does not return JSON.
      }
      throw new Error(message);
    }
    if (!response.body) {
      throw new Error('This browser cannot stream the download to a file.');
    }

    const writable = await fileHandle.createWritable();
    const reader = response.body.getReader();
    const totalBytes = Number(response.headers.get('content-length')) || 0;
    let downloadedBytes = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value) {
          await writable.write(value);
          downloadedBytes += value.byteLength;
          onProgress?.(
            totalBytes ? Math.min(100, downloadedBytes / totalBytes * 100) : null,
            downloadedBytes
          );
        }
      }
      await writable.close();
    } catch (error) {
      await reader.cancel();
      await writable.abort?.();
      throw error;
    }
    return 'saved';
  }

  initMovieUpload(file: File): Observable<any> {
    return this.http.post(`${this.MOVIE_MAKER_URL}/upload/init`, {
      fileName: file.name,
      size: file.size,
      mimeType: file.type
    });
  }

  getMovieUploadStatus(uploadId: string): Observable<any> {
    return this.http.get(
      `${this.MOVIE_MAKER_URL}/upload/${encodeURIComponent(uploadId)}/status`
    );
  }

  uploadMovieChunk(
    uploadId: string,
    index: number,
    chunk: Blob,
    sha256: string
  ): Observable<HttpEvent<any>> {
    const request = new HttpRequest(
      'POST',
      `${this.MOVIE_MAKER_URL}/upload/chunk`,
      chunk,
      {
        headers: new HttpHeaders({
          'Content-Type': 'application/octet-stream',
          'X-Chunk-SHA256': sha256,
          'X-Upload-Id': uploadId,
          'X-Chunk-Index': String(index)
        }),
        reportProgress: true
      }
    );
    return this.http.request(request);
  }

  completeMovieUpload(uploadId: string): Observable<any> {
    return this.http.post(`${this.MOVIE_MAKER_URL}/upload/complete`, { uploadId });
  }

  startMovieJob(options: {
    uploadId: string;
    durationMinutes: 10 | 15;
    quality: 'standard' | 'high';
    audioMode: 'original' | 'muted' | 'licensed-music';
    copyrightSafe: boolean;
    analysisMode: 'fast_visual' | 'transcript_aware';
    editingStyle: 'clean' | 'cinematic' | 'social';
  }): Observable<any> {
    return this.http.post(`${this.MOVIE_MAKER_URL}/process`, options);
  }

  getMovieJobStatus(jobId: string): Observable<any> {
    return this.http.get(
      `${this.MOVIE_MAKER_URL}/process/${encodeURIComponent(jobId)}/status`
    );
  }

  getMovieDownloadUrl(jobId: string, download = false): string {
    const url = `${this.MOVIE_MAKER_URL}/download/${encodeURIComponent(jobId)}`;
    return download ? `${url}?download=1` : url;
  }
}