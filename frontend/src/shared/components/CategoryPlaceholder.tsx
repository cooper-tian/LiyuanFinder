import {
  Backpack,
  BatteryCharging,
  BookOpenText,
  Coffee,
  DeviceMobile,
  Eyeglasses,
  Headphones,
  IdentificationCard,
  Key,
  Laptop,
  Package,
  TShirt,
  Umbrella,
  Wallet,
} from "@phosphor-icons/react";
import type { Icon } from "@phosphor-icons/react";
import { useI18n } from "@/shared/i18n";

interface CategoryPlaceholderProps {
  category?: string;
  subcategory?: string;
  size?: "sm" | "md" | "lg";
}

function resolveCategoryIcon(
  category?: string,
  subcategory?: string,
): { IconComponent: Icon; zh: string; en: string } {
  const text = `${category || ""} ${subcategory || ""}`.toLowerCase();

  if (/(耳机|airpods|音频|音箱)/.test(text)) {
    return { IconComponent: Headphones, zh: "音频耳机", en: "Audio" };
  }
  if (/(手机|iphone|华为|小米|电话)/.test(text)) {
    return { IconComponent: DeviceMobile, zh: "手机数码", en: "Phone" };
  }
  if (/(电脑|平板|ipad|笔记本电脑|macbook)/.test(text)) {
    return { IconComponent: Laptop, zh: "电脑平板", en: "Laptop" };
  }
  if (/(充电|电源|数据线|适配器|插头)/.test(text)) {
    return { IconComponent: BatteryCharging, zh: "充电配件", en: "Charger" };
  }
  if (/(卡|证件|学生证|身份证|校园卡|一卡通|银行卡)/.test(text)) {
    return { IconComponent: IdentificationCard, zh: "证件卡类", en: "ID / Card" };
  }
  if (/(伞)/.test(text)) {
    return { IconComponent: Umbrella, zh: "雨伞", en: "Umbrella" };
  }
  if (/(水杯|保温杯|杯子|水壶)/.test(text)) {
    return { IconComponent: Coffee, zh: "水杯饮具", en: "Bottle" };
  }
  if (/(钥匙|门禁)/.test(text)) {
    return { IconComponent: Key, zh: "钥匙门禁", en: "Keys" };
  }
  if (/(钱包|卡包)/.test(text)) {
    return { IconComponent: Wallet, zh: "钱包卡包", en: "Wallet" };
  }
  if (/(包|书包|背包|箱包|手提袋)/.test(text)) {
    return { IconComponent: Backpack, zh: "箱包", en: "Bag" };
  }
  if (/(书|教材|笔记|文具|笔|本子|学习)/.test(text)) {
    return { IconComponent: BookOpenText, zh: "书籍文具", en: "Books" };
  }
  if (/(眼镜|墨镜)/.test(text)) {
    return { IconComponent: Eyeglasses, zh: "眼镜", en: "Glasses" };
  }
  if (/(衣|外套|帽|围巾|服饰|鞋)/.test(text)) {
    return { IconComponent: TShirt, zh: "衣物服饰", en: "Apparel" };
  }
  return { IconComponent: Package, zh: category || "日常物品", en: "Item" };
}

export function CategoryPlaceholder({
  category,
  subcategory,
  size = "md",
}: CategoryPlaceholderProps) {
  const { locale } = useI18n();
  const { IconComponent, zh, en } = resolveCategoryIcon(category, subcategory);
  const iconSize = size === "sm" ? 26 : size === "lg" ? 42 : 34;

  return (
    <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 bg-[#F4F4F5] text-[#52525B] select-none">
      <IconComponent size={iconSize} weight="duotone" className="text-[#7A1B33]/80" />
      {size !== "sm" && (
        <span className="text-[11px] font-medium text-[#71717A]">
          {locale === "en" ? en : zh}
        </span>
      )}
    </div>
  );
}
