import { CompletedSectionComponent } from './completed-section.component';
import { Download } from '../interfaces';

describe('Completed gallery presentation', () => {
  // These presentation helpers do not depend on injected services.
  const component = Object.create(CompletedSectionComponent.prototype) as CompletedSectionComponent;
  const gallery = (names: string[]) => ({
    title: 'Original title',
    url: 'https://www.facebook.com/post/123?token=private',
    gallery_files: names.map((filename) => ({ filename, size: 100 })),
  }) as Download;

  it('shows only the source hostname for gallery headings', () => {
    expect(component.completedTitle(gallery(['one.jpg', 'two.jpg']))).toBe('www.facebook.com');
    expect(component.completedTitle({ title: 'Video title' } as Download)).toBe('Video title');
  });

  it('shows the filename directly for a single gallery result', () => {
    expect(component.completedTitle(gallery(['folder/alice_caption_01.jpg']))).toBe('alice_caption_01.jpg');
    expect(component.completedTitle(gallery(['folder/alice_clip_01.mp4']))).toBe('alice_clip_01.mp4');
  });

  it('hides aggregate size only for all-image galleries', () => {
    expect(component.isImageGallery(gallery(['one.JPG', 'two.webp']))).toBe(true);
    expect(component.isImageGallery(gallery(['one.jpg', 'two.mp4']))).toBe(false);
    expect(component.isImageGallery(gallery([]))).toBe(false);
  });

  it('previews only browser image formats, never video or HTML', () => {
    expect(component.isImageFile('folder/one.avif')).toBe(true);
    expect(component.isImageFile('folder/video.mp4')).toBe(false);
    expect(component.isImageFile('folder/page.html')).toBe(false);
  });

  it('recognizes video attachments in mixed galleries', () => {
    expect(component.isVideoFile('folder/clip_01.mp4')).toBe(true);
    expect(component.isVideoFile('folder/clip_02.WEBM')).toBe(true);
    expect(component.isVideoFile('folder/photo.jpg')).toBe(false);
  });
});
