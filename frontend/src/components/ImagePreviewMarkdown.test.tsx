import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ImagePreviewMarkdown from './ImagePreviewMarkdown'

afterEach(() => {
  vi.restoreAllMocks()
})

it('opens an image preview with zoom and reset controls', () => {
  vi.spyOn(HTMLDialogElement.prototype, 'showModal').mockImplementation(function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
  })
  vi.spyOn(HTMLDialogElement.prototype, 'close').mockImplementation(function (this: HTMLDialogElement) {
    this.removeAttribute('open')
  })
  render(<ImagePreviewMarkdown>{'![Screenshot](/screenshot.png)'}</ImagePreviewMarkdown>)

  fireEvent.click(screen.getByRole('button', { name: '放大图片：Screenshot' }))
  const dialog = screen.getByRole('dialog', { name: 'Screenshot' })
  const image = within(dialog).getByRole('img', { name: 'Screenshot' })
  expect(dialog).toHaveClass('image-preview-dialog')
  expect(image).toHaveStyle({ transform: 'scale(1)' })

  fireEvent.click(screen.getByRole('button', { name: '放大图片' }))
  expect(image).toHaveStyle({ transform: 'scale(1.25)' })
  fireEvent.click(screen.getByRole('button', { name: '缩小图片' }))
  expect(image).toHaveStyle({ transform: 'scale(1)' })
  fireEvent.click(screen.getByRole('button', { name: '放大图片' }))
  fireEvent.click(within(dialog).getByRole('button', { name: '重置图片大小' }))
  expect(image).toHaveStyle({ transform: 'scale(1)' })

  const enlarge = within(dialog).getByRole('button', { name: '放大图片' })
  const shrink = within(dialog).getByRole('button', { name: '缩小图片' })
  for (let i = 0; i < 15; i++) fireEvent.click(enlarge)
  expect(image).toHaveStyle({ transform: 'scale(4)' })
  expect(enlarge).toBeDisabled()
  for (let i = 0; i < 16; i++) fireEvent.click(shrink)
  expect(image).toHaveStyle({ transform: 'scale(0.5)' })
  expect(shrink).toBeDisabled()

  fireEvent.click(within(dialog).getByRole('button', { name: '关闭图片预览' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '放大图片：Screenshot' }))
  expect(within(screen.getByRole('dialog')).getByRole('img')).toHaveStyle({ transform: 'scale(1)' })
})
