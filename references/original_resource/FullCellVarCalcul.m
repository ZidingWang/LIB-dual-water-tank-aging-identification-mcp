function RMSE = FullCellVarCalcul(x, x_Cathode, OCV_Cathode, ...
                                  x_Anode,   OCV_Anode, ...
                                  Volt_FullCell, Cap_FullCell, I)
    % x = [y0, Cp, x0, Cn, R]

    y_0 = x(1);  C_p = x(2);
    x_0 = x(3);  C_n = x(4);
    R   = x(5);

    % ------- 计算正负极化学计量比 -------
    y = y_0 - Cap_FullCell./C_p;
    x = x_0 + Cap_FullCell./C_n;

    % 打印一下范围，方便我们看有没有飞掉
    fprintf('y: [%g, %g], x: [%g, %g]\n', min(y), max(y), min(x), max(x));

    % ------- 半电池插值（暂时不用 penalty、不判断越界） -------
    OCV_Cathode_Calcul = interp1(x_Cathode, OCV_Cathode, y, 'pchip', 'extrap');
    OCV_Anode_Calcul   = interp1(x_Anode,   OCV_Anode,   x, 'pchip', 'extrap');

    % ------- 整电池端电压 -------
    Volt_Calcul = OCV_Cathode_Calcul - OCV_Anode_Calcul + I*R;

    % ------- 计算 RMSE -------
    diffV = Volt_FullCell - Volt_Calcul;
    RMSE = sqrt(mean(diffV.^2));

    fprintf('RMSE = %.6f\n', RMSE);
end
