export interface MapControlsLabels {
  zoomIn: string;
  zoomOut: string;
  locate: string;
  home: string;
}

export interface MapControlsProps {
  onZoomIn: () => void;
  onZoomOut: () => void;
  onLocate?: () => void;
  onHome?: () => void;
  disabled?: boolean;
  homeDisabled?: boolean;
  container?: HTMLElement | null;
  labels: MapControlsLabels;
  className?: string;
}
