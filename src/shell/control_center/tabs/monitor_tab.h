#pragma once

#include "core/timer_manager.h"
#include "shell/control_center/tab.h"

#include <chrono>
#include <string>
#include <vector>

class BrightnessService;
class Button;
class ConfigService;
class Flex;
class Glyph;
class Label;
class Renderer;
class ScrollView;
class Slider;

class MonitorTab : public Tab {
public:
  MonitorTab(BrightnessService* brightness, ConfigService* config);

  std::unique_ptr<Flex> create() override;
  std::unique_ptr<Flex> createHeaderActions() override;
  void setActive(bool active) override;
  void onClose() override;
  bool dragging() const noexcept;

private:
  void doLayout(Renderer& renderer, float contentWidth, float bodyHeight) override;
  void doUpdate(Renderer& renderer) override;
  void syncHeaderActions();
  void rebuildCards(Renderer& renderer);
  void queueBrightness(const std::string& displayId, float value);
  void flushPendingBrightness(bool force = false);
  void startScaleAnimation(const std::string& displayId, float targetScale);
  void applyDisplayScaleImmediate(const std::string& displayId, float scaleValue);
  void scheduleRecenterControlCenter();

  BrightnessService* m_brightness = nullptr;
  ConfigService* m_configService = nullptr;

  struct DisplayCard {
    std::string displayId;
    Flex* card = nullptr;
    Label* nameLabel = nullptr;
    Label* detailsLabel = nullptr;
    Glyph* icon = nullptr;
    Slider* slider = nullptr;
    Label* valueLabel = nullptr;
    Slider* scaleSlider = nullptr;
    Label* scaleValueLabel = nullptr;
    std::vector<std::pair<int, Button*>> scalePresetButtons;
    float lastBrightness = -1.0F;
    float lastOutputScale = -1.0F;
    bool lastControllable = true;
    std::string lastDisplayInfo;
  };

  Flex* m_rootLayout = nullptr;
  Flex* m_emptyState = nullptr;
  ScrollView* m_cardsScroll = nullptr;
  Flex* m_cardsLayout = nullptr;
  Button* m_rescanButton = nullptr;
  std::vector<DisplayCard> m_cards;
  std::string m_lastDisplayListKey;

  std::string m_pendingDisplayId;
  float m_pendingBrightness = -1.0F;
  float m_lastSentBrightness = -1.0F;
  std::chrono::steady_clock::time_point m_lastCommitAt;
  std::chrono::steady_clock::time_point m_ignoreStateUntil;
  Timer m_debounceTimer;
  Timer m_scaleAnimTimer;
  Timer m_recenterTimer;
  std::string m_scaleAnimDisplayId;
  float m_scaleAnimStart = 1.0F;
  float m_scaleAnimTarget = 1.0F;
  float m_scaleAnimLastSent = -1.0F;
  int m_scaleAnimStep = 0;
  int m_scaleAnimTotalSteps = 0;
  bool m_syncingSlider = false;
  bool m_active = false;
};
