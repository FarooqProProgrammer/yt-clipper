import { describe, expect, it } from 'vitest'
import { duration, locateTime, moveSegment, removeSegment, splitAt, trimSegment, type Segment } from './timeline'

const clips: Segment[] = [{ id: 'a', start: 2, end: 8 }, { id: 'b', start: 12, end: 16 }]

describe('timeline editing', () => {
  it('maps edited timeline time to the original video', () => {
    expect(duration(clips)).toBe(10)
    expect(locateTime(clips, 7)).toEqual({ index: 1, sourceTime: 13 })
    expect(locateTime(clips, 10)).toEqual({ index: 1, sourceTime: 16 })
  })

  it('splits a segment at the timeline playhead without losing frames', () => {
    expect(splitAt(clips, 3, 'new')).toEqual([
      { id: 'a', start: 2, end: 5 }, { id: 'new', start: 5, end: 8 }, clips[1],
    ])
    expect(splitAt(clips, 0, 'new')).toEqual(clips)
  })

  it('trims a selected edge without crossing the other edge', () => {
    expect(trimSegment(clips, 'a', 'start', 4)[0]).toEqual({ id: 'a', start: 4, end: 8 })
    expect(trimSegment(clips, 'a', 'end', 1)[0]).toEqual({ id: 'a', start: 2, end: 2.1 })
  })

  it('removes and reorders the chosen segment', () => {
    expect(removeSegment(clips, 'a')).toEqual([clips[1]])
    expect(moveSegment(clips, 'b', -1)).toEqual([clips[1], clips[0]])
    expect(moveSegment(clips, 'a', -1)).toEqual(clips)
  })
})
