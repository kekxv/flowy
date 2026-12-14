import { useEffect, useMemo, useRef, useState, type ComponentProps } from 'react'
import { X, ZoomIn, ZoomOut } from 'lucide-react'
import MarkdownContent from './MarkdownContent'
import type { Components } from 'react-markdown'

type Props = Omit<ComponentProps<typeof MarkdownContent>, 'components'> & {
  components?: Components
}

/** Markdown renderer with an accessible lightbox for inline images. */
export default function ImagePreviewMarkdown({ components, ...props }: Props) {
  const [image, setImage] = useState<{ src: string; alt: string } | null>(null)
  const [zoom, setZoom] = useState(1)
  const dialogRef = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!image || !dialog) return
    setZoom(1)
    if (dialog.showModal) dialog.showModal()
    else dialog.setAttribute('open', '')
    return () => { if (dialog.open && dialog.close) dialog.close() }
  }, [image])

  // Keep the renderer type stable. ReactMarkdown uses component identity when
  // reconciling nodes; recreating this function on every live edit remounts all
  // rendered images and makes the browser's scroll anchoring jump the preview.
  const imageComponent = useMemo<Components['img']>(() => ({ src, alt }) => {
    if (!src) return null
    return <button type="button" className="my-2 inline-flex max-w-full cursor-zoom-in rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500" aria-label={`放大图片：${alt || '图片'}`} onClick={() => setImage({ src, alt: alt || '图片' })}>
      <img src={src} alt={alt || ''} loading="lazy" className="max-h-[70vh] max-w-full rounded-lg object-contain" />
    </button>
  }, [])
  const markdownComponents = useMemo(() => ({ ...components, img: imageComponent }), [components, imageComponent])

  return <>
    <MarkdownContent {...props} components={markdownComponents} />
    <dialog ref={dialogRef} className="image-preview-dialog" aria-label={image?.alt || '图片预览'} onCancel={() => setImage(null)} onClick={event => { if (event.target === event.currentTarget) setImage(null) }}>
      {image && <div className="image-preview-shell">
        <div className="image-preview-toolbar" aria-label="图片缩放控制">
          <button type="button" aria-label="缩小图片" title="缩小" disabled={zoom <= 0.5} onClick={() => setZoom(value => Math.max(0.5, +(value - 0.25).toFixed(2)))}><ZoomOut size={19} /></button>
          <button type="button" className="image-preview-zoom-reset" aria-label="重置图片大小" title="重置为 100%" onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</button>
          <button type="button" aria-label="放大图片" title="放大" disabled={zoom >= 4} onClick={() => setZoom(value => Math.min(4, +(value + 0.25).toFixed(2)))}><ZoomIn size={19} /></button>
          <button type="button" className="image-preview-close" aria-label="关闭图片预览" title="关闭" onClick={() => setImage(null)}><X size={21} /></button>
        </div>
        <div className="image-preview-stage" onClick={event => { if (event.target === event.currentTarget) setImage(null) }}>
          <img src={image.src} alt={image.alt} className="image-preview-full" style={{ transform: `scale(${zoom})` }} />
        </div>
        {image.alt !== '图片' && <p className="image-preview-caption">{image.alt}</p>}
      </div>}
    </dialog>
  </>
}
