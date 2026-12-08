#include "shell/control_center/tabs/monitor_tab.h"

#include "config/config_service.h"
#include "i18n/i18n.h"
#include "render/core/renderer.h"
#include "shell/panel/panel_button_style.h"
#include "shell/panel/panel_manager.h"
#include "system/brightness_service.h"
#include "ui/builders.h"
#include "ui/controls/scroll_view.h"
#include "ui/palette.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <map>
#include <memory>
#include <string>
#include <sys/wait.h>
#include <unistd.h>

using namespace control_center;

namespace {

  constexpr float kBrightnessSyncEpsilon = 0.005F;
  constexpr float kMinOutputScale = 0.75F;
  constexpr float kMaxOutputScale = 2.00F;
  constexpr float kOutputScaleStep = 0.05F;
  constexpr std::array<int, 6> kScalePresets = {75, 100, 125, 150, 175, 200};
  constexpr auto kBrightnessCommitInterval = std::chrono::milliseconds(16);
  constexpr auto kBrightnessStateHoldoff = std::chrono::milliseconds(180);

  float detectOutputScale(const BrightnessDisplay& display) {
    if (display.physicalWidth > 0 && display.physicalHeight > 0 && display.logicalWidth > 0
        && display.logicalHeight > 0) {
      const double scaleX = static_cast<double>(display.physicalWidth) / static_cast<double>(display.logicalWidth);
      const double scaleY = static_cast<double>(display.physicalHeight) / static_cast<double>(display.logicalHeight);
      const float avg = static_cast<float>((scaleX + scaleY) * 0.5);
      return std::clamp(std::round(avg * 20.0F) / 20.0F, kMinOutputScale, kMaxOutputScale);
    }
    return std::clamp(static_cast<float>(std::max(1, display.scale)), kMinOutputScale, kMaxOutputScale);
  }

  std::string formatScalePercent(float scaleValue) {
    return std::to_string(static_cast<int>(std::lround(scaleValue * 100.0F))) + "%";
  }

  void persistDisplayScaleToNiri(const std::string& displayId, float scaleValue) {
    if (displayId.empty()) {
      return;
    }
    for (const char ch : displayId) {
      const bool ok = (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9')
          || ch == '-' || ch == '_' || ch == '.';
      if (!ok) {
        return;
      }
    }
    const char* home = std::getenv("HOME");
    if (home == nullptr || home[0] == '\0') {
      return;
    }
    const std::filesystem::path niriDir = std::filesystem::path(home) / ".config" / "niri";
    std::error_code ec;
    if (!std::filesystem::is_directory(niriDir, ec)) {
      return;
    }
    const std::filesystem::path filePath = niriDir / "outputs-scale.kdl";
    std::map<std::string, std::string> saved;
    if (std::ifstream in(filePath); in.is_open()) {
      std::string line;
      std::string currentOutput;
      while (std::getline(in, line)) {
        const auto first = line.find_first_not_of(" \t\r\n");
        if (first == std::string::npos) {
          continue;
        }
        const std::string_view trimmed(line.data() + first, line.size() - first);
        if (trimmed.starts_with("output \"")) {
          const auto endQuote = trimmed.find('"', 8);
          if (endQuote != std::string_view::npos) {
            currentOutput = std::string(trimmed.substr(8, endQuote - 8));
          }
        } else if (!currentOutput.empty() && trimmed.starts_with("scale ")) {
          std::string val(trimmed.substr(6));
          while (!val.empty() && (val.back() == ' ' || val.back() == '\t' || val.back() == '\r' || val.back() == '\n')) {
            val.pop_back();
          }
          if (!val.empty()) {
            saved[currentOutput] = val;
          }
        } else if (trimmed.starts_with("}")) {
          currentOutput.clear();
        }
      }
    }

    char scaleBuf[16];
    std::snprintf(scaleBuf, sizeof(scaleBuf), "%.2f", static_cast<double>(scaleValue));
    saved[displayId] = scaleBuf;

    const std::filesystem::path tmpPath = niriDir / ".outputs-scale.kdl.tmp";
    {
      std::ofstream out(tmpPath, std::ios::trunc);
      if (!out.is_open()) {
        return;
      }
      out << "// Managed by Nexora Shell Monitor tab — persistent display scale overrides.\n";
      for (const auto& [outName, outScale] : saved) {
        out << "output \"" << outName << "\" {\n    scale " << outScale << "\n}\n";
      }
      out.flush();
      if (!out.good()) {
        return;
      }
    }
    std::filesystem::rename(tmpPath, filePath, ec);
  }

  std::string buildDisplayListKey(const std::vector<BrightnessDisplay>& displays) {
    std::string key;
    for (const auto& d : displays) {
      key += d.id;
      key += d.controllable ? ":1" : ":0";
      key += ';';
    }
    return key;
  }

  std::string formatDisplayInfo(const BrightnessDisplay& display) {
    // Show the native hardware resolution; the fractionally-scaled logical size confuses
    // users who expect the panel's real pixel count. The scale is surfaced separately below.
    const int physicalWidth = display.physicalWidth;
    const int physicalHeight = display.physicalHeight;
    const int width = physicalWidth > 0 ? physicalWidth : display.logicalWidth;
    const int height = physicalHeight > 0 ? physicalHeight : display.logicalHeight;
    std::string resolutionText = i18n::tr("control-center.display.unknown-resolution");
    if (width > 0 && height > 0) {
      resolutionText = std::to_string(width) + "x" + std::to_string(height);
    }

    const int logicalWidth = display.logicalWidth;
    const int logicalHeight = display.logicalHeight;
    if (physicalWidth <= 0 || physicalHeight <= 0 || logicalWidth <= 0 || logicalHeight <= 0) {
      return resolutionText;
    }

    const double scaleX = static_cast<double>(physicalWidth) / static_cast<double>(logicalWidth);
    const double scaleY = static_cast<double>(physicalHeight) / static_cast<double>(logicalHeight);
    const double scale = std::max(0.01, (scaleX + scaleY) * 0.5);
    const int scalePercent = static_cast<int>(std::lround(scale * 100.0));
    return resolutionText + " @ " + std::to_string(scalePercent) + "%";
  }

  std::string formatBrightnessValue(const BrightnessDisplay& display, float brightness) {
    if (!display.controllable) {
      return i18n::tr("control-center.display.disabled");
    }
    return std::to_string(static_cast<int>(std::round(brightness * 100.0F))) + "%";
  }

} // namespace

MonitorTab::MonitorTab(BrightnessService* brightness, ConfigService* config)
    : m_brightness(brightness), m_configService(config) {}

std::unique_ptr<Flex> MonitorTab::create() {
  const float scale = contentScale();

  auto tab = ui::column({
      .out = &m_rootLayout,
      .align = FlexAlign::Stretch,
      .gap = Style::spaceMd * scale,
  });

  auto cardsScroll = ui::scrollView({
      .out = &m_cardsScroll,
      .contentScale = scale,
      .scrollbarVisible = true,
      .viewportPaddingH = 0.0F,
      .viewportPaddingV = 0.0F,
      .flexGrow = 1.0F,
      .configure = [](ScrollView& scrollView) {
        scrollView.clearFill();
        scrollView.clearBorder();
      },
  });
  m_cardsLayout = cardsScroll->content();
  m_cardsLayout->setDirection(FlexDirection::Vertical);
  m_cardsLayout->setAlign(FlexAlign::Stretch);
  m_cardsLayout->setGap(Style::spaceMd * scale);
  tab->addChild(std::move(cardsScroll));

  // Empty state (shown when no displays are known)
  auto emptyState = ui::column(
      {.out = &m_emptyState,
       .align = FlexAlign::Center,
       .justify = FlexJustify::Center,
       .flexGrow = 1.0F,
       .visible = false},
      ui::label({
          .text = i18n::tr("control-center.display.no-displays"),
          .fontSize = Style::fontSizeBody * scale,
          .color = colorSpecFromRole(ColorRole::OnSurfaceVariant),
      })
  );
  tab->addChild(std::move(emptyState));

  return tab;
}

std::unique_ptr<Flex> MonitorTab::createHeaderActions() {
  const float scale = contentScale();
  auto row = ui::row(
      {.align = FlexAlign::Center, .gap = Style::spaceSm * scale},
      ui::button({
          .out = &m_rescanButton,
          .glyph = "refresh",
          .tooltip = i18n::tr("control-center.display.rescan"),
          .onClick =
              [this] {
                if (m_brightness != nullptr) {
                  m_brightness->requestDdcRescan();
                }
              },
          .configure = [scale](Button& button) { panel_button_style::configureHeaderIconButton(button, scale); },
      })
  );
  syncHeaderActions();
  return row;
}

// The rescan only re-runs ddcutil detect, so it is meaningless without DDC/CI.
void MonitorTab::syncHeaderActions() {
  if (m_rescanButton != nullptr) {
    m_rescanButton->setVisible(m_configService != nullptr && m_configService->config().brightness.enableDdcutil);
  }
}

void MonitorTab::setActive(bool active) {
  const bool becameActive = active && !m_active;
  m_active = active;
  if (becameActive && m_brightness != nullptr) {
    m_brightness->requestDdcRefresh();
  }
}

void MonitorTab::onClose() {
  flushPendingBrightness(true);
  m_debounceTimer.stop();
  m_scaleAnimTimer.stop();
  m_recenterTimer.stop();
  m_rootLayout = nullptr;
  m_emptyState = nullptr;
  m_cardsScroll = nullptr;
  m_cardsLayout = nullptr;
  m_rescanButton = nullptr;
  m_cards.clear();
  m_lastDisplayListKey.clear();
}

bool MonitorTab::dragging() const noexcept {
  return std::ranges::any_of(m_cards, [&](const auto& card) {
    return (card.slider != nullptr && card.slider->dragging())
        || (card.scaleSlider != nullptr && card.scaleSlider->dragging());
  });
}

void MonitorTab::doLayout(Renderer& renderer, float contentWidth, float bodyHeight) {
  if (m_rootLayout == nullptr) {
    return;
  }

  rebuildCards(renderer);

  m_rootLayout->setSize(contentWidth, bodyHeight);
  m_rootLayout->layout(renderer);

  const float scale = contentScale();
  const float cardWidth =
      std::max(1.0F, m_cardsScroll != nullptr ? m_cardsScroll->contentViewportWidth() : contentWidth);
  const float cardInnerWidth = std::max(1.0F, cardWidth - Style::spaceMd * scale * 2.0F);
  const float headerTextMaxWidth =
      std::max(1.0F, cardInnerWidth - Style::fontSizeTitle * scale - Style::spaceSm * scale);
  for (auto& card : m_cards) {
    if (card.card != nullptr) {
      card.card->setMinWidth(cardWidth);
    }
    if (card.nameLabel != nullptr) {
      card.nameLabel->setMaxLines(1);
      card.nameLabel->setMaxWidth(headerTextMaxWidth);
    }
    if (card.detailsLabel != nullptr) {
      card.detailsLabel->setMaxLines(1);
      card.detailsLabel->setMaxWidth(cardInnerWidth);
    }
  }

  m_rootLayout->layout(renderer);
}

void MonitorTab::doUpdate(Renderer& renderer) {
  rebuildCards(renderer);

  syncHeaderActions();

  if (m_brightness == nullptr) {
    return;
  }

  const auto now = std::chrono::steady_clock::now();

  for (auto& card : m_cards) {
    const auto* display = m_brightness->findDisplay(card.displayId);
    if (display == nullptr || card.slider == nullptr) {
      continue;
    }

    card.slider->setEnabled(display->controllable);

    const std::string infoText = formatDisplayInfo(*display);
    if (card.detailsLabel != nullptr && card.lastDisplayInfo != infoText) {
      card.detailsLabel->setText(infoText);
      card.lastDisplayInfo = infoText;
    }

    const float currentOutputScale = detectOutputScale(*display);
    if (card.scaleSlider != nullptr && !card.scaleSlider->dragging()
        && std::abs(currentOutputScale - card.lastOutputScale) >= 0.01F) {
      m_syncingSlider = true;
      card.scaleSlider->setValue(currentOutputScale);
      m_syncingSlider = false;
      if (card.scaleValueLabel != nullptr) {
        card.scaleValueLabel->setText(formatScalePercent(currentOutputScale));
      }
      const int pct = static_cast<int>(std::lround(currentOutputScale * 100.0F));
      for (const auto& [presetPct, presetBtn] : card.scalePresetButtons) {
        if (presetBtn != nullptr) {
          presetBtn->setVariant(presetPct == pct ? ButtonVariant::Primary : ButtonVariant::Default);
        }
      }
      card.lastOutputScale = currentOutputScale;
    }

    if (!display->controllable) {
      if (card.valueLabel != nullptr) {
        card.valueLabel->setText(formatBrightnessValue(*display, display->brightness));
      }
      if (!card.slider->dragging() && std::abs(display->brightness - card.lastBrightness) >= kBrightnessSyncEpsilon) {
        m_syncingSlider = true;
        card.slider->setValue(display->brightness);
        m_syncingSlider = false;
        card.lastBrightness = display->brightness;
      }
      card.lastControllable = false;
      continue;
    }

    const bool isDragging = card.slider->dragging();
    const bool isPending = m_pendingDisplayId == card.displayId && m_pendingBrightness >= 0.0F;
    const bool holdState = isDragging
        && m_lastSentBrightness >= 0.0F
        && now < m_ignoreStateUntil
        && std::abs(display->brightness - m_lastSentBrightness) > 0.02F;

    const float minBrightness = m_configService->config().brightness.minimumBrightness;
    const float displayedBrightness = std::clamp(
        isPending ? m_pendingBrightness : (holdState ? m_lastSentBrightness : display->brightness), minBrightness, 1.0F
    );

    if (!isDragging
        && (!card.lastControllable || std::abs(displayedBrightness - card.lastBrightness) >= kBrightnessSyncEpsilon)) {
      m_syncingSlider = true;
      card.slider->setValue(displayedBrightness);
      m_syncingSlider = false;
      if (card.valueLabel != nullptr) {
        card.valueLabel->setText(formatBrightnessValue(*display, displayedBrightness));
      }
      card.lastBrightness = displayedBrightness;
    }
    card.lastControllable = true;
  }
}

void MonitorTab::rebuildCards(Renderer& /*renderer*/) {
  if (m_brightness == nullptr || m_cardsLayout == nullptr) {
    return;
  }

  const auto& displays = m_brightness->displays();
  const std::string key = buildDisplayListKey(displays);
  if (key == m_lastDisplayListKey) {
    return;
  }
  m_lastDisplayListKey = key;

  // Remove old cards
  for (auto& card : m_cards) {
    if (card.card != nullptr) {
      m_cardsLayout->removeChild(card.card);
    }
  }
  m_cards.clear();

  // Show/hide empty state
  const bool empty = displays.empty();
  if (m_emptyState != nullptr) {
    m_emptyState->setVisible(empty);
  }
  if (m_cardsScroll != nullptr) {
    m_cardsScroll->setVisible(!empty);
  }

  if (empty) {
    return;
  }

  const float scale = contentScale();

  for (const auto& display : displays) {
    // Card container
    auto card = ui::column({
        .configure = [scale, opacity = panelCardOpacity()](Flex& section) {
          applySectionCardStyle(section, scale, opacity);
          section.setGap(Style::spaceMd * scale);
        },
    });

    Glyph* iconPtr = nullptr;
    Label* nameLabelPtr = nullptr;
    auto headerRow = ui::row(
        {.align = FlexAlign::Center, .gap = Style::spaceSm * scale},
        ui::glyph({
            .out = &iconPtr,
            .glyph = "device-desktop",
            .glyphSize = Style::fontSizeTitle * scale,
            .color = colorSpecFromRole(ColorRole::OnSurface),
        }),
        ui::label({
            .out = &nameLabelPtr,
            .text = display.label,
            .fontSize = Style::fontSizeBody * scale,
            .fontWeight = FontWeight::Bold,
            .color = colorSpecFromRole(ColorRole::OnSurface),
            .flexGrow = 1.0F,
        })
    );
    card->addChild(std::move(headerRow));

    const std::string infoText = formatDisplayInfo(display);
    Label* detailsLabelPtr = nullptr;
    card->addChild(
        ui::label({
            .out = &detailsLabelPtr,
            .text = infoText,
            .fontSize = Style::fontSizeCaption * scale,
            .color = colorSpecFromRole(ColorRole::OnSurfaceVariant),
        })
    );

    // Slider row: sun icon + slider + percentage
    auto sliderRow = ui::row(
        {.align = FlexAlign::Center, .gap = Style::spaceSm * scale},
        ui::glyph({
            .glyph = "brightness-low",
            .glyphSize = Style::fontSizeTitle * scale,
            .color = colorSpecFromRole(ColorRole::OnSurfaceVariant),
        })
    );

    const std::string displayId = display.id;
    const float minBrightness = m_configService->config().brightness.minimumBrightness;
    Slider* sliderPtr = nullptr;
    auto slider = ui::slider({
        .out = &sliderPtr,
        .minValue = minBrightness,
        .maxValue = 1.0F,
        .step = 0.01F,
        .value = std::max(display.brightness, minBrightness),
        .enabled = display.controllable,
        .trackHeight = Style::sliderTrackHeight * scale,
        .thumbSize = Style::sliderThumbSize * scale,
        .controlHeight = Style::controlHeight * scale,
        .flexGrow = 1.0F,
        .onValueChanged =
            [this, displayId](double value) {
              if (m_syncingSlider) {
                return;
              }
              const auto* currentDisplay = m_brightness != nullptr ? m_brightness->findDisplay(displayId) : nullptr;
              if (currentDisplay == nullptr || !currentDisplay->controllable) {
                return;
              }
              const auto brightness = static_cast<float>(value);
              queueBrightness(displayId, brightness);
              // Update the value label immediately
              for (auto& c : m_cards) {
                if (c.displayId == displayId && c.valueLabel != nullptr) {
                  c.valueLabel->setText(formatBrightnessValue(*currentDisplay, brightness));
                  c.lastBrightness = brightness;
                  break;
                }
              }
            },
        .onDragEnd = [this] { flushPendingBrightness(true); },
    });
    sliderRow->addChild(std::move(slider));

    Label* valueLabelPtr = nullptr;
    sliderRow->addChild(
        ui::glyph({
            .glyph = "brightness-high",
            .glyphSize = Style::fontSizeTitle * scale,
            .color = colorSpecFromRole(ColorRole::OnSurfaceVariant),
        })
    );
    sliderRow->addChild(
        ui::label({
            .out = &valueLabelPtr,
            .text = formatBrightnessValue(display, display.brightness),
            .fontSize = Style::fontSizeBody * scale,
            .color = colorSpecFromRole(ColorRole::OnSurfaceVariant),
            .minWidth = Style::controlHeightLg * scale,
        })
    );

    card->addChild(std::move(sliderRow));

    // Scale row: icon + slider (75% - 200%) + percentage
    const float initialOutputScale = detectOutputScale(display);
    const int initialScalePct = static_cast<int>(std::lround(initialOutputScale * 100.0F));
    auto scaleRow = ui::row(
        {.align = FlexAlign::Center, .gap = Style::spaceSm * scale},
        ui::glyph({
            .glyph = "zoom-in",
            .glyphSize = Style::fontSizeTitle * scale,
            .color = colorSpecFromRole(ColorRole::OnSurfaceVariant),
        })
    );

    Slider* scaleSliderPtr = nullptr;
    Label* scaleValueLabelPtr = nullptr;
    auto scaleSlider = ui::slider({
        .out = &scaleSliderPtr,
        .minValue = kMinOutputScale,
        .maxValue = kMaxOutputScale,
        .step = kOutputScaleStep,
        .value = initialOutputScale,
        .enabled = true,
        .trackHeight = Style::sliderTrackHeight * scale,
        .thumbSize = Style::sliderThumbSize * scale,
        .controlHeight = Style::controlHeight * scale,
        .flexGrow = 1.0F,
        .onValueChanged =
            [this, displayId](double value) {
              if (m_syncingSlider) {
                return;
              }
              const float snapped = std::clamp(
                  std::round(static_cast<float>(value) * 20.0F) / 20.0F, kMinOutputScale, kMaxOutputScale
              );
              const int pct = static_cast<int>(std::lround(snapped * 100.0F));
              for (auto& c : m_cards) {
                if (c.displayId == displayId) {
                  if (c.scaleValueLabel != nullptr) {
                    c.scaleValueLabel->setText(formatScalePercent(snapped));
                  }
                  for (const auto& [presetPct, presetBtn] : c.scalePresetButtons) {
                    if (presetBtn != nullptr) {
                      presetBtn->setVariant(presetPct == pct ? ButtonVariant::Primary : ButtonVariant::Default);
                    }
                  }
                  c.lastOutputScale = snapped;
                  break;
                }
              }
            },
        .onDragEnd =
            [this, displayId] {
              for (const auto& c : m_cards) {
                if (c.displayId == displayId && c.scaleSlider != nullptr) {
                  const float snapped = std::clamp(
                      std::round(static_cast<float>(c.scaleSlider->value()) * 20.0F) / 20.0F,
                      kMinOutputScale, kMaxOutputScale
                  );
                  startScaleAnimation(displayId, snapped);
                  break;
                }
              }
            },
    });
    scaleRow->addChild(std::move(scaleSlider));
    scaleRow->addChild(
        ui::label({
            .out = &scaleValueLabelPtr,
            .text = formatScalePercent(initialOutputScale),
            .fontSize = Style::fontSizeBody * scale,
            .color = colorSpecFromRole(ColorRole::OnSurfaceVariant),
            .minWidth = Style::controlHeightLg * scale,
        })
    );
    card->addChild(std::move(scaleRow));

    // Scale quick presets (75% .. 200%)
    std::vector<std::pair<int, Button*>> presetButtons;
    auto presetRow = ui::row({.align = FlexAlign::Center, .justify = FlexJustify::SpaceBetween, .gap = Style::spaceXs * scale});
    for (const int pct : kScalePresets) {
      Button* btnPtr = nullptr;
      const float targetScale = static_cast<float>(pct) / 100.0F;
      presetRow->addChild(
          ui::button({
              .out = &btnPtr,
              .text = std::to_string(pct) + "%",
              .fontSize = Style::fontSizeCaption * scale,
              .variant = (pct == initialScalePct) ? ButtonVariant::Primary : ButtonVariant::Default,
              .onClick =
                  [this, displayId, targetScale, pct] {
                    for (auto& c : m_cards) {
                      if (c.displayId == displayId) {
                        if (c.scaleSlider != nullptr) {
                          m_syncingSlider = true;
                          c.scaleSlider->setValue(targetScale);
                          m_syncingSlider = false;
                        }
                        if (c.scaleValueLabel != nullptr) {
                          c.scaleValueLabel->setText(formatScalePercent(targetScale));
                        }
                        for (const auto& [presetPct, presetBtn] : c.scalePresetButtons) {
                          if (presetBtn != nullptr) {
                            presetBtn->setVariant(presetPct == pct ? ButtonVariant::Primary : ButtonVariant::Default);
                          }
                        }
                        c.lastOutputScale = targetScale;
                        break;
                      }
                    }
                    startScaleAnimation(displayId, targetScale);
                  },
              .configure =
                  [scale](Button& button) {
                    button.setFlexGrow(1.0F);
                    button.setMinHeight(Style::controlHeightSm * scale);
                    button.setStyleRadius(Style::radiusSm * scale);
                  },
          })
      );
      presetButtons.emplace_back(pct, btnPtr);
    }
    card->addChild(std::move(presetRow));

    auto* cardPtr = card.get();
    m_cardsLayout->addChild(std::move(card));

    m_cards.push_back(
        DisplayCard{
            .displayId = display.id,
            .card = cardPtr,
            .nameLabel = nameLabelPtr,
            .detailsLabel = detailsLabelPtr,
            .icon = iconPtr,
            .slider = sliderPtr,
            .valueLabel = valueLabelPtr,
            .scaleSlider = scaleSliderPtr,
            .scaleValueLabel = scaleValueLabelPtr,
            .scalePresetButtons = std::move(presetButtons),
            .lastBrightness = display.brightness,
            .lastOutputScale = initialOutputScale,
            .lastControllable = display.controllable,
            .lastDisplayInfo = infoText,
        }
    );
  }
}

void MonitorTab::queueBrightness(const std::string& displayId, float value) {
  m_pendingDisplayId = displayId;
  m_pendingBrightness = value;

  const auto now = std::chrono::steady_clock::now();
  if (now - m_lastCommitAt >= kBrightnessCommitInterval) {
    flushPendingBrightness();
    return;
  }

  if (!m_debounceTimer.active()) {
    m_debounceTimer.start(kBrightnessCommitInterval, [this] { flushPendingBrightness(); });
  }
}

void MonitorTab::flushPendingBrightness(bool /*force*/) {
  m_debounceTimer.stop();

  if (m_pendingBrightness < 0.0F || m_brightness == nullptr) {
    return;
  }

  const auto* display = m_brightness->findDisplay(m_pendingDisplayId);
  if (display == nullptr || !display->controllable) {
    m_pendingBrightness = -1.0F;
    return;
  }

  m_brightness->setBrightness(m_pendingDisplayId, m_pendingBrightness);
  m_lastSentBrightness = m_pendingBrightness;
  m_lastCommitAt = std::chrono::steady_clock::now();
  m_ignoreStateUntil = m_lastCommitAt + kBrightnessStateHoldoff;
  m_pendingBrightness = -1.0F;
}

void MonitorTab::startScaleAnimation(const std::string& displayId, float targetScale) {
  if (displayId.empty()) {
    return;
  }
  const float clampedTarget = std::clamp(targetScale, kMinOutputScale, kMaxOutputScale);
  float startScale = clampedTarget;
  if (m_brightness != nullptr) {
    if (const auto* display = m_brightness->findDisplay(displayId); display != nullptr) {
      startScale = detectOutputScale(*display);
    }
  }
  const float delta = std::abs(clampedTarget - startScale);
  m_scaleAnimTimer.stop();
  m_recenterTimer.stop();
  if (delta < 0.01F) {
    applyDisplayScaleImmediate(displayId, clampedTarget);
    persistDisplayScaleToNiri(displayId, clampedTarget);
    scheduleRecenterControlCenter();
    return;
  }

  // Smooth eased steps over ~1.8s–3.5s depending on scale jump size.
  const int stepIntervalMs = 110;
  const int durationMs = std::clamp(static_cast<int>(1600.0F + delta * 1800.0F), 1600, 3500);
  m_scaleAnimDisplayId = displayId;
  m_scaleAnimStart = startScale;
  m_scaleAnimTarget = clampedTarget;
  m_scaleAnimLastSent = startScale;
  m_scaleAnimStep = 0;
  m_scaleAnimTotalSteps = std::max(8, durationMs / stepIntervalMs);

  m_scaleAnimTimer.startRepeating(std::chrono::milliseconds(stepIntervalMs), [this] {
    m_scaleAnimStep++;
    const float t = std::clamp(
        static_cast<float>(m_scaleAnimStep) / static_cast<float>(m_scaleAnimTotalSteps), 0.0F, 1.0F
    );
    // EaseInOutCubic
    const float eased = t < 0.5F ? 4.0F * t * t * t : 1.0F - std::pow(-2.0F * t + 2.0F, 3.0F) * 0.5F;
    const float raw = m_scaleAnimStart + (m_scaleAnimTarget - m_scaleAnimStart) * eased;
    const float quantized = (t >= 1.0F) ? m_scaleAnimTarget : std::round(raw * 100.0F) / 100.0F;
    if (std::abs(quantized - m_scaleAnimLastSent) >= 0.005F || t >= 1.0F) {
      applyDisplayScaleImmediate(m_scaleAnimDisplayId, quantized);
      m_scaleAnimLastSent = quantized;
    }
    if (m_scaleAnimStep >= m_scaleAnimTotalSteps) {
      m_scaleAnimTimer.stop();
      persistDisplayScaleToNiri(m_scaleAnimDisplayId, m_scaleAnimTarget);
      scheduleRecenterControlCenter();
    }
  });
}

void MonitorTab::scheduleRecenterControlCenter() {
  m_recenterTimer.stop();
  m_recenterTimer.start(std::chrono::milliseconds(160), [this] {
    m_recenterTimer.stop();
    if (auto* pm = PanelManager::current(); pm != nullptr && pm->isOpenPanel("control-center")) {
      pm->closePanel(false);
      pm->openPanel("control-center", PanelOpenRequest{.context = "monitor"});
    }
  });
}

void MonitorTab::applyDisplayScaleImmediate(const std::string& displayId, float scaleValue) {
  if (displayId.empty()) {
    return;
  }
  const float clamped = std::clamp(scaleValue, kMinOutputScale, kMaxOutputScale);
  char scaleBuf[16];
  std::snprintf(scaleBuf, sizeof(scaleBuf), "%.2f", static_cast<double>(clamped));

  const pid_t pid = ::fork();
  if (pid == 0) {
    if (::fork() == 0) {
      std::string outputArg = displayId;
      std::string scaleArg = scaleBuf;
      char cmd[] = "niri";
      char argMsg[] = "msg";
      char argOutput[] = "output";
      char argScale[] = "scale";
      char* argv[] = {cmd, argMsg, argOutput, outputArg.data(), argScale, scaleArg.data(), nullptr};
      ::execvp(cmd, argv);
      ::_exit(127);
    }
    ::_exit(0);
  }
  if (pid > 0) {
    int status = 0;
    (void)::waitpid(pid, &status, 0);
  }
}
