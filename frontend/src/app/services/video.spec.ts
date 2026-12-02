import { TestBed } from '@angular/core/testing';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting
} from '@angular/common/http/testing';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { movieMakerErrorMessage, VideoService } from './video';
import { environment } from '../../environments/environment';

describe('VideoService', () => {
  let service: VideoService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()]
    });
    service = TestBed.inject(VideoService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('should be created', () => {
    expect(service).toBeTruthy();
  });

  it('uses the structured backend error message', () => {
    const error = new HttpErrorResponse({
      error: { success: false, message: 'The upload is incomplete.' },
      status: 409
    });

    expect(movieMakerErrorMessage(error, 'Fallback')).toBe('The upload is incomplete.');
  });

  it('starts short generation in fast visual mode with the selected template', () => {
    service.processVideo('source.mp4', {
      analysisMode: 'fast_visual',
      editingStyle: 'social'
    }).subscribe();

    const request = http.expectOne(
      `${service.API_URL}/process/source.mp4`
    );
    expect(request.request.body).toEqual({
      analysisMode: 'fast_visual',
      editingStyle: 'social',
      outputFormat: '9:16',
      voiceVolume: 0.2,
      musicVolume: 0.08,
      musicTrack: null
    });
    request.flush({ success: true, clips: [] });
  });

  it('resolves generated clip downloads against the configured API host', () => {
    const url = service.getDownloadUrl('/api/videos/clip-download/job/clip.mp4');

    expect(url).toBe(
      `${environment.apiUrl.replace(/\/api$/, '')}/api/videos/clip-download/job/clip.mp4`
    );
    expect(url).not.toContain('localhost');
  });

  it('requests the licensed music catalog through the configured API base', () => {
    service.getMusicCatalog().subscribe();

    const request = http.expectOne(`${service.API_URL.replace(/\/videos$/, '')}/editor/catalog`);
    expect(request.request.method).toBe('GET');
    request.flush({ success: true, music: [] });
  });

  it('handles empty or invalid JSON responses without showing parser errors', () => {
    const emptyResponse = new HttpErrorResponse({
      error: null,
      status: 500
    });
    const invalidJsonResponse = new HttpErrorResponse({
      error: new SyntaxError('Unexpected end of JSON input'),
      status: 500
    });

    expect(movieMakerErrorMessage(emptyResponse, 'Backend returned no usable response.'))
      .toBe('Backend returned no usable response.');
    expect(movieMakerErrorMessage(invalidJsonResponse, 'Backend returned no usable response.'))
      .toBe('Backend returned no usable response.');
  });

  it('sends each movie upload chunk with its upload ID and integrity hash', () => {
    service.uploadMovieChunk('00000000-0000-4000-8000-000000000000', 2, new Blob(['chunk']), 'a'.repeat(64))
      .subscribe();

    const request = http.expectOne(`${service.MOVIE_MAKER_URL}/upload/chunk`);
    expect(request.request.method).toBe('POST');
    expect(request.request.headers.get('X-Upload-Id')).toBe('00000000-0000-4000-8000-000000000000');
    expect(request.request.headers.get('X-Chunk-Index')).toBe('2');
    expect(request.request.headers.get('X-Chunk-SHA256')).toBe('a'.repeat(64));
    request.flush({ success: true });
  });
});
