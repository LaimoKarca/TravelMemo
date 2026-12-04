export interface TemporalEvidence {
  source: 'position' | 'NEXT'
  anchor_id: string
  trip_id: string
  trip_version: number
  hops: number
  direction: 'next' | 'prev'
  steps: Array<{
    event_id: string
    place_name: string
    date: string
    position: number
    version: number
  }>
  end_steps?: TemporalEvidence['steps']
}
